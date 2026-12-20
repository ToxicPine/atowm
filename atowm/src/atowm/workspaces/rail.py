"""Collapsible task rail and its workspace sections."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, replace

import cairo
from atowm_common.colors import accent

from atowm.model import SECTIONS, Catalogue, Task
from atowm.theme import chrome
from atowm.ui.bindings import Gtk, Layer
from atowm.ui.motion import Transition, enabled
from atowm.ui.shortcuts import LEGEND
from atowm.ui.widgets import box, label, optical_label

WIDTH = 244


class Monitors:
    """Keep colors attached to Sway connector names through focus and layout changes."""

    def __init__(self) -> None:
        self.styles: dict[str, Gtk.CssProvider] = {}

    def register(self, output: str) -> None:
        if output in self.styles:
            return
        color = accent(len(self.styles))
        provider = Gtk.CssProvider()
        provider.load_from_data(
            (
                f".stripe {{ background: {color}; box-shadow: 1px 0 6px alpha({color},.38); }}"
                f".target {{ box-shadow: inset 3px 0 {color}; }}"
                f".combo {{ color: {color}; }}"
            ).encode()
        )
        self.styles[output] = provider

    def apply(self, widget: Gtk.Widget, output: str) -> None:
        widget.get_style_context().add_provider(
            self.styles[output], Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1
        )

    def stripe(self, output: str, focused: bool, animate: bool = False) -> Gtk.Box:
        mark = box(style="stripe")
        mark.set_size_request(3, -1)
        self.apply(mark, output)
        if not focused:
            mark.get_style_context().add_class("secondary-output")
        if animate:

            def highlight(progress: float) -> None:
                mark.set_opacity(progress)
                inset = round(11 * (1 - progress))
                mark.set_margin_top(inset)
                mark.set_margin_bottom(inset)

            highlight(0)
            Transition(mark, highlight).play(1, 165)
        return mark


class RailBody(Gtk.Box):
    """Paint the frame in one coordinate space, under the native GTK controls."""

    def __init__(self) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.set_size_request(WIDTH, -1)
        self.get_style_context().add_class("rail")
        self._headers: list[Gtk.Widget] = []
        lip = box()
        lip.set_size_request(-1, chrome.LIP)
        self.add(lip)
        self.connect("draw", self.paint)

    def add_section(self, section: Gtk.Widget, header: Gtk.Widget, *, expand: bool = False) -> None:
        self._headers.append(header)
        self.pack_start(section, expand, True, 0)

    def paint(self, _: Gtk.Widget, cr: cairo.Context) -> None:
        chrome.rail(self, cr)
        first = True
        for header in self._headers:
            if not header.get_mapped():
                continue
            origin = header.translate_coordinates(self, 0, 0)
            if origin is None:
                continue
            cr.save()
            cr.translate(0, origin[1])
            chrome.band(
                cr,
                self.get_allocated_width(),
                header.get_allocated_height(),
                first=first,
                hover=bool(header.get_state_flags() & Gtk.StateFlags.PRELIGHT),
            )
            cr.restore()
            first = False


def grip(toggle: Callable[[], None], *, collapsed: bool) -> Gtk.Button:
    action = "Expand sidebar" if collapsed else "Collapse sidebar"
    button = Gtk.Button()
    button.get_style_context().add_class("grip")
    button.set_size_request(chrome.GRIP_WIDTH, chrome.GRIP_HEIGHT)
    button.set_tooltip_text(f"{action}  ·  Super+B")
    button.get_accessible().set_name(action)
    button.connect("clicked", lambda _: toggle())
    button.connect("draw", chrome.grip, collapsed)
    return button


def footer(toggle: Gtk.Button) -> Gtk.Overlay:
    area = Gtk.Overlay()
    base = box(style="grain")
    base.set_margin_end(chrome.RIM)
    legend = box(True, 1, "legend")
    legend.set_margin_start(6)
    legend.set_margin_end(4)
    legend.set_margin_top(6)
    legend.set_margin_bottom(6)
    legend.connect("draw", chrome.hints)
    for shortcut, title in LEGEND:
        row = box(spacing=7)
        row.add(label(title))
        rule = Gtk.Separator()
        rule.set_valign(Gtk.Align.CENTER)
        row.pack_start(rule, True, True, 0)
        row.add(label(shortcut, "shortcut"))
        legend.add(row)
    base.pack_start(legend, True, True, 0)
    area.add(base)
    toggle.set_halign(Gtk.Align.END)
    toggle.set_valign(Gtk.Align.CENTER)
    area.add_overlay(toggle)
    return area


class Rail(Gtk.Stack):
    """Only the expanded rail reserves space. The closed tab is its own small surface."""

    def __init__(self, window: Gtk.Window, catalogue: Catalogue, toggle: Callable[[], None]) -> None:
        super().__init__()
        self.window = window
        self.set_homogeneous(False)
        self.body = RailBody()
        self.sections = {name: Section(name, catalogue) for name in SECTIONS}
        for name, group in self.sections.items():
            self.body.add_section(group, group.header, expand=name == "Active")
        self.handle = grip(toggle, collapsed=False)
        self.body.add(footer(self.handle))
        self.add_named(self.body, "open")
        self.edge = grip(toggle, collapsed=True)
        self.add_named(self.edge, "collapsed")

    def collapse(self, collapsed: bool) -> None:
        Layer.set_exclusive_zone(self.window, -1 if collapsed else WIDTH)
        Layer.set_anchor(self.window, Layer.Edge.TOP, not collapsed)
        Layer.set_margin(self.window, Layer.Edge.BOTTOM, 10 if collapsed else 0)
        self.set_visible_child_name("collapsed" if collapsed else "open")


@dataclass
class Row:
    widget: Gtk.Box
    snapshot: Task
    output: str | None
    focused: bool


class WorkspaceList(Gtk.Box):
    """Keep unchanged buttons, timers and in-flight focus cues alive across updates."""

    def __init__(self) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.rows: dict[str, Row] = {}

    def sync(
        self,
        tasks: Mapping[str, Task],
        visible: dict[str, str],
        focused: str,
        build: Callable[[str, Task], Gtk.Box],
    ) -> None:
        for name in self.rows.keys() - tasks.keys():
            self.rows.pop(name).widget.destroy()
        for name, task in tasks.items():
            row = self.rows.get(name)
            output = visible.get(name)
            selected = name == focused
            if row and (row.snapshot, row.output, row.focused) == (task, output, selected):
                continue
            if row:
                self.rows.pop(name).widget.destroy()
            widget = build(name, task)
            self.rows[name] = Row(widget, replace(task), output, selected)
            self.add(widget)
            widget.show_all()
        if list(self.rows) != list(tasks):
            self.rows = {name: self.rows[name] for name in tasks}
            for index, row in enumerate(self.rows.values()):
                self.reorder_child(row.widget, index)


class Section(Gtk.Box):
    """Keep the header in place and scroll only the tasks under it."""

    def __init__(self, name: str, catalogue: Catalogue) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        top = name in ("Pinned", "Active")
        if not top:
            self.get_style_context().add_class("docked")
        self.name = name
        self.catalogue = catalogue
        self.header = Gtk.ToggleButton()
        self.header.get_style_context().add_class("band")
        self.header.get_accessible().set_name(name)
        self.header.set_active(name == "Active")
        strip = box(spacing=8)
        fold = box(style="fold")
        fold.set_valign(Gtk.Align.CENTER)
        self.arrow = Gtk.DrawingArea()
        self.arrow.connect("draw", chrome.fold, self.header)
        self.arrow.set_size_request(19, 11)
        fold.add(self.arrow)
        strip.add(fold)
        strip.pack_start(optical_label(name.upper(), "section"), True, True, 0)
        self.signal = label("")
        self.signal.set_name("alert")
        strip.add(self.signal)
        self.count = optical_label("", "count")
        self.count.set_xalign(0.5)
        strip.add(self.count)
        self.header.add(strip)
        self.add(self.header)

        # Keep on-screen workspaces outside both the fold and its scrolling viewport.
        self.onscreen = WorkspaceList()
        self.onscreen.set_margin_end(chrome.RIM)
        self.add(self.onscreen)
        self.rows = WorkspaceList()
        self.reveal = Gtk.Revealer()
        self.reveal.set_transition_type(
            Gtk.RevealerTransitionType.SLIDE_DOWN if top else Gtk.RevealerTransitionType.SLIDE_UP
        )
        self.reveal.add(self.rows)
        # A sliding revealer allocates its child the full natural height.
        # The viewport must enclose it to keep long lists scrollable.
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_margin_end(chrome.RIM)
        self.scroll.set_propagate_natural_height(True)
        self.scroll.add(self.reveal)
        self.pack_start(self.scroll, False, True, 0)
        self.show_all()
        self.set_no_show_all(True)
        self.has_scroll_rows = False
        self.header.connect("toggled", self.toggle)
        self.reveal.connect("notify::child-revealed", self.update_scrollbar)
        self.toggle(self.header)

    def update_scrollbar(self, *_: object) -> None:
        # A native scrollbar imposes a minimum height even for an empty list.
        # Let the fold animate all the way to zero before reserving any space.
        opened = self.has_scroll_rows and self.header.get_active() and self.reveal.get_child_revealed()
        self.scroll.set_policy(
            Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC if opened else Gtk.PolicyType.EXTERNAL
        )

    def toggle(self, button: Gtk.ToggleButton) -> None:
        opened = button.get_active()
        self.arrow.queue_draw()
        self.reveal.set_transition_duration(150 if enabled(self.catalogue) else 0)
        self.reveal.set_reveal_child(opened)
        self.signal.set_visible(not opened)
        self.update_scrollbar()

    def refresh(self, hidden: Collection[Task], visible_count: int) -> None:
        total = len(hidden) + visible_count
        self.has_scroll_rows = bool(hidden)
        self.set_visible(bool(total) or self.name == "Active")
        self.count.set_text(f"{total:02}")
        self.signal.set_text("●" if any(task.attention for task in hidden) else "")
        self.update_scrollbar()
