"""Collapsible task rail and its workspace sections."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, replace

from atowm.model import Catalogue, Task
from atowm.theme.accents import accent
from atowm.ui.bindings import Gtk
from atowm.ui.motion import Transition, enabled
from atowm.ui.widgets import box, label, optical_label

WIDTH = 244
EDGE = 7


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


class Rail(Gtk.Stack):
    """Switch widths once per toggle so tiled clients only have to resize once."""

    def __init__(self, toggle: Callable[[], None]) -> None:
        super().__init__()
        self.set_homogeneous(False)
        self.body = box(True, style="rail")
        self.body.set_size_request(WIDTH, -1)
        self.add_named(self.body, "open")
        self.edge = Gtk.Button()
        self.edge.set_name("railEdge")
        self.edge.set_size_request(EDGE, -1)
        self.edge.set_tooltip_text("Expand sidebar  ·  Super+B")
        self.edge.get_accessible().set_name("Expand sidebar")
        self.edge.connect("clicked", lambda _: toggle())
        grip = box(style="grip")
        grip.set_size_request(-1, 52)
        grip.set_valign(Gtk.Align.CENTER)
        self.edge.add(grip)
        self.add_named(self.edge, "collapsed")

    def collapse(self, collapsed: bool) -> None:
        self.set_visible_child_name("collapsed" if collapsed else "open")


@dataclass
class Row:
    widget: Gtk.Box
    snapshot: Task | None
    output: str | None
    focused: bool


class WorkspaceList(Gtk.Box):
    """Keep unchanged buttons, timers and in-flight focus cues alive across updates."""

    def __init__(self) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.rows: dict[str, Row] = {}

    def sync(
        self,
        tasks: Mapping[str, Task | None],
        visible: dict[str, str],
        focused: str,
        build: Callable[[str, Task | None], Gtk.Box],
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
            self.rows[name] = Row(widget, replace(task) if task else None, output, selected)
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
        self.name = name
        self.catalogue = catalogue
        self.header = Gtk.ToggleButton()
        self.header.get_style_context().add_class("band")
        self.header.get_accessible().set_name(name)
        self.header.set_active(name == "Active")
        strip = box(spacing=8)
        self.arrow = optical_label("", "chevron")
        self.arrow.set_size_request(12, -1)
        strip.add(self.arrow)
        strip.pack_start(optical_label(name.upper(), "section"), True, True, 0)
        self.signal = label("")
        self.signal.set_name("alert")
        strip.add(self.signal)
        self.count = optical_label("", "count")
        strip.add(self.count)
        self.header.add(strip)
        self.add(self.header)

        # Keep on-screen workspaces outside both the fold and its scrolling viewport.
        self.onscreen = WorkspaceList()
        self.add(self.onscreen)
        self.rows = WorkspaceList()
        self.reveal = Gtk.Revealer()
        top = name in ("Pinned", "Active")
        self.reveal.set_transition_type(
            Gtk.RevealerTransitionType.SLIDE_DOWN if top else Gtk.RevealerTransitionType.SLIDE_UP
        )
        self.reveal.add(self.rows)
        # A sliding revealer allocates its child the full natural height.
        # The viewport must enclose it to keep long lists scrollable.
        self.scroll = Gtk.ScrolledWindow()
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
        self.arrow.set_text("▾" if opened else "▸")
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
