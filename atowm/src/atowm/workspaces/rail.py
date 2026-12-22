"""Collapsible task rail and its workspace sections."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

import cairo
from atowm_common.colors import accent

from atowm.keybindings import Keybindings, Rows
from atowm.model import SECTIONS, Catalogue, Task
from atowm.theme import chrome
from atowm.ui import glyphs
from atowm.ui.bindings import Gdk, GLib, Gtk, Layer
from atowm.ui.motion import RESIZE, Transition, ease_in_out, enabled
from atowm.ui.widgets import ActionMenu, TextLines, box, clipped_label, label, optical_label, set_class

if TYPE_CHECKING:
    from atowm.session.shell import Shell

WIDTH = 244


@dataclass(frozen=True, kw_only=True)
class Options:
    maxDockedRows: int = 3
    showToggleButton: bool = True
    showShortcutHints: bool = True

    def __post_init__(self) -> None:
        if self.maxDockedRows < 1:
            raise ValueError("sidebar.maxDockedRows must be positive")


class Monitors:
    """Keep colors attached to Sway connector names through focus and layout changes."""

    def __init__(self) -> None:
        self.styles: dict[str, Gtk.CssProvider] = {}

    def register(self, output: str) -> None:
        if output in self.styles:
            return
        color = accent(len(self.styles))
        provider = Gtk.CssProvider()
        provider.load_from_data(f"@define-color outputAccent {color};".encode())
        self.styles[output] = provider

    def apply(self, widget: Gtk.Widget, output: str) -> None:
        widget.get_style_context().add_provider(
            self.styles[output], Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1
        )

    def remove(self, widget: Gtk.Widget, output: str) -> None:
        widget.get_style_context().remove_provider(self.styles[output])


class RailBody(Gtk.Box):
    """Paint the frame in one coordinate space, under the native GTK controls."""

    def __init__(self) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.count_insets: dict[Gtk.Widget, int] = {}
        self.set_size_request(WIDTH, -1)
        self.get_style_context().add_class("rail")
        self._headers: list[Gtk.Widget] = []
        lip = box()
        lip.set_size_request(-1, chrome.LIP)
        self.add(lip)
        self.connect("draw", self.paint)

    def add_section(self, section: Gtk.Widget, header: Gtk.Widget, *, expand: bool = False) -> None:
        self._headers.append(header)
        section.connect("size-allocate", self.redraw_join)
        self.pack_start(section, expand, True, 0)

    def redraw_join(self, section: Gtk.Widget, area: Gdk.Rectangle) -> None:
        # A fold can change the trim on a stationary neighbour (e.g. Snoozed
        # below Working). GTK only invalidates the moving section by default.
        width = chrome.RIM + chrome.JOIN
        edge = area.y + area.height
        self.queue_draw_area(area.x + area.width - width, edge - chrome.JOIN, width, 2 * chrome.JOIN)

    def paint(self, widget: Gtk.Widget, cr: cairo.Context) -> None:
        chrome.rail(self, cr)
        _, top, _, bottom = cr.clip_extents()
        # A repaint can cover only one side of a join. Measure both neighbours
        # before clipping, including rows that stay visible in a folded section.
        bands = []
        for header in self._headers:
            if not header.get_mapped():
                continue
            origin = header.translate_coordinates(self, 0, 0)
            if origin is None:
                continue
            y = origin[1]
            bands.append((header, y, y + header.get_allocated_height()))

        for i, (header, y, end) in enumerate(bands):
            if y - chrome.JOIN >= bottom:
                break
            if end + chrome.JOIN <= top:
                continue
            cr.save()
            cr.translate(0, y)
            chrome.band(
                cr,
                self.get_allocated_width(),
                end - y,
                above=y - bands[i - 1][2] if i else None,
                below=bands[i + 1][1] - end if i + 1 < len(bands) else None,
                hover=bool(header.get_state_flags() & Gtk.StateFlags.PRELIGHT),
                count_inset=self.count_insets.get(header, 0),
            )
            cr.restore()


def grip(toggle: Callable[[], None], keys: Keybindings, *, collapsed: bool) -> Gtk.Button:
    action = "Expand sidebar" if collapsed else "Collapse sidebar"
    button = Gtk.Button()
    button.get_style_context().add_class("grip")
    button.set_size_request(chrome.GRIP_WIDTH, chrome.GRIP_HEIGHT)
    button.set_tooltip_text(keys.hint("sidebar", action))
    button.get_accessible().set_name(action)
    button.connect("clicked", lambda _: toggle())
    button.connect("draw", chrome.grip, collapsed)
    return button


def footer_trim(*docked: Gtk.Widget) -> Gtk.DrawingArea:
    trim = Gtk.DrawingArea()
    trim.set_size_request(-1, 6)
    trim.set_margin_end(chrome.RIM)
    trim.set_no_show_all(True)
    trim.connect("draw", chrome.footer_trim)

    def update(*_: object) -> None:
        trim.set_visible(not any(section.get_visible() for section in docked))

    for section in docked:
        section.connect("notify::visible", update)
    update()
    return trim


def footer(toggle: Gtk.Button | None, hints: Rows) -> Gtk.Widget:
    base = box(style="grain")
    base.set_margin_end(chrome.RIM)
    legend = TextLines("legend")
    notched = toggle is not None
    set_class(legend, "notched", notched)
    legend.set_margin_start(6)
    legend.set_margin_end(4 if notched else 6)
    legend.set_margin_top(6)
    legend.set_margin_bottom(6)
    legend.connect("draw", chrome.hints, notched)
    if notched:
        legend.set_size_request(-1, chrome.GRIP_HEIGHT)
    for shortcut, title in hints:
        row = box(spacing=7)
        row.add(label(title))
        rule = Gtk.Separator()
        rule.set_valign(Gtk.Align.CENTER)
        row.pack_start(rule, True, True, 0)
        row.add(clipped_label(shortcut, "shortcut", 15))
        legend.add(row)
    base.pack_start(legend, True, True, 0)
    if toggle is None:
        return base
    area = Gtk.Overlay()
    area.add(base)
    toggle.set_halign(Gtk.Align.END)
    toggle.set_valign(Gtk.Align.CENTER)
    area.add_overlay(toggle)
    return area


class Rail(Gtk.Stack):
    """Only the expanded rail reserves space. The closed tab is its own small surface."""

    def __init__(
        self,
        window: Gtk.Window,
        catalogue: Catalogue,
        toggle: Callable[[], None],
        options: Options,
        keys: Keybindings,
    ) -> None:
        super().__init__()
        self.window = window
        self.set_homogeneous(False)
        hints = keys.legend() if options.showShortcutHints else ()
        # Only Sway sees Super while a client has keyboard focus. Its guide
        # supplies the matching hints, even when the regular rail is collapsed.
        self.guide_hints = tuple(
            pair for pair in hints if keys.first("guideHold") and pair[0].startswith("Super+")
        )
        hints = tuple(pair for pair in hints if pair not in self.guide_hints)
        self.body = RailBody()
        self.sections = {name: Section(name, catalogue, options.maxDockedRows) for name in SECTIONS}
        for name, group in self.sections.items():
            self.body.add_section(group, group.header, expand=name == "Active")
        self.handle = grip(toggle, keys, collapsed=False) if options.showToggleButton else None
        opened: Gtk.Widget = self.body
        if hints:
            self.body.add(footer_trim(self.sections["Working"], self.sections["Snoozed"]))
            self.body.add(footer(self.handle, hints))
        elif self.handle is not None:
            # Follow folds, new rows and scrolling, which all move content past the grip.
            self.body.connect("size-allocate", self.content_moved)
            for section in self.sections.values():
                section.scroll.get_vadjustment().connect("value-changed", self.content_moved)
            self.connect("destroy", self.cancel_clearance)
            opened = Gtk.Overlay()
            opened.add(self.body)
            self.handle.set_halign(Gtk.Align.END)
            self.handle.set_valign(Gtk.Align.END)
            self.handle.set_margin_bottom(10)
            opened.add_overlay(self.handle)
        self.add_named(opened, "open")
        self.clearance: int | None = None
        self.edge = grip(toggle, keys, collapsed=True) if options.showToggleButton else None
        if self.edge is not None:
            self.add_named(self.edge, "collapsed")

    def content_moved(self, *_: object) -> None:
        # GTK ignores resize requests while it is allocating children. Outrank
        # drawing, so that the inset is at most one frame behind.
        if self.clearance is None:
            self.clearance = GLib.idle_add(self.clear_grip, priority=GLib.PRIORITY_HIGH_IDLE)

    def cancel_clearance(self, *_: object) -> None:
        if self.clearance is not None:
            GLib.source_remove(self.clearance)
            self.clearance = None

    def clear_grip(self) -> bool:
        """Inset only the content beside the floating grip. The scrollbar runs behind it."""
        self.clearance = None
        for section in self.sections.values():
            if section.header.get_mapped():
                inset = self.grip_inset(section.header)
                if inset != self.body.count_insets.get(section.header, 0):
                    self.body.count_insets[section.header] = inset
                    section.count.set_margin_end(inset)
                    self.body.queue_draw()
            for row in section.members.values():
                if row.get_mapped():
                    row.set_insets(self.grip_inset(row.details), self.grip_inset(row.actions))
        return GLib.SOURCE_REMOVE

    def grip_inset(self, widget: Gtk.Widget) -> int:
        origin = widget.translate_coordinates(self.handle, 0, 0) if self.handle else None
        if origin is None or not -widget.get_allocated_height() < origin[1] < chrome.GRIP_HEIGHT:
            return 0
        return chrome.GRIP_WIDTH - chrome.RIM

    @property
    def expanded(self) -> bool:
        return self.window.get_visible() and self.get_visible_child_name() == "open"

    def collapse(self, collapsed: bool) -> None:
        Layer.set_exclusive_zone(self.window, -1 if collapsed else WIDTH)
        Layer.set_anchor(self.window, Layer.Edge.TOP, not collapsed)
        Layer.set_margin(self.window, Layer.Edge.BOTTOM, 10 if collapsed else 0)
        if self.edge is not None:
            self.set_visible_child_name("collapsed" if collapsed else "open")
        self.window.set_visible(not collapsed or self.edge is not None)


def task_actions(ui: Shell, task: Task) -> ActionMenu:
    actions = ActionMenu("Task actions")
    actions.add_action(
        "Unpin" if task.pinned else "Pin", glyphs.PIN, lambda: ui.edit_workspace(task, "pin")
    )
    if task.attention:
        actions.add_action("Dismiss attention", glyphs.CHECK, lambda: ui.edit_workspace(task, "ack"))
    if task.status == "snoozed":
        actions.add_action("Wake", glyphs.SUN, lambda: ui.edit_workspace(task, "wake"))
    else:
        actions.add_action("Snooze", glyphs.MOON, lambda: ui.edit_workspace(task, "snooze"))
    if task.remote:
        actions.add_action("Recover remote windows…", glyphs.RECOVER, lambda: ui.recover(task))
    actions.add_action(
        "Close workspace…",
        glyphs.CLOSE,
        lambda: ui.close_workspace(task, confirm=True),
        destructive=True,
    )
    return actions


class Row(Gtk.Box):
    """Keep task content, branch subscriptions and clocks alive across focus moves."""

    def __init__(self, ui: Shell, task: Task, insets: tuple[int, int] = (0, 0)) -> None:
        super().__init__()
        self.snapshot = replace(task)
        self.output: str | None = None
        self.focused = False
        self.get_style_context().add_class("row")
        self.gutter = box()
        self.gutter.set_size_request(3, -1)
        self.add(self.gutter)
        content = Gtk.Overlay()
        self.details = ui.activity.content(task)
        self.open_button = Gtk.Button()
        self.open_button.add(self.details)
        self.open_button.connect("clicked", lambda _: ui.open(task))
        content.add(self.open_button)
        self.actions = task_actions(ui, task)
        self.actions.set_halign(Gtk.Align.END)
        self.actions.set_valign(Gtk.Align.START)
        # Keep the project line outside the menu's anchor rectangle.
        self.actions.set_margin_top(27)
        content.add_overlay(self.actions)
        self.pack_start(content, True, True, 0)
        self.set_insets(*insets)

    def set_insets(self, details: int, actions: int) -> None:
        """Move the labels and menu trigger without shrinking the row's hit area."""
        self.insets = details, actions
        self.details.set_margin_end(details)
        self.actions.set_margin_end(actions)
        self.actions.offset = chrome.RIM + actions

    def highlight(self, ui: Shell, output: str | None, focused: bool, animate: bool) -> None:
        if (self.output, self.focused) == (output, focused):
            return
        if output != self.output:
            if self.output:
                ui.monitors.remove(self.gutter, self.output)
            if output:
                ui.monitors.apply(self.gutter, output)
            set_class(self.gutter, "stripe", output is not None)
            set_class(self, "row", output is None)
            set_class(self, "selected", output is not None)
        self.output, self.focused = output, focused
        set_class(self.gutter, "arriving", focused and animate)
        set_class(self, "secondary-output", output is not None and not focused)
        tip = output + (" · Keyboard focus" if focused else "") if output else None
        self.open_button.set_tooltip_text(tip)


class Section(Gtk.Box):
    """Keep the header in place and scroll only the tasks under it."""

    def __init__(self, name: str, catalogue: Catalogue, max_docked_rows: int) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        top = name in ("Pinned", "Active")
        self.limit = None if top else max_docked_rows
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
        self.count = optical_label("00", "count")
        self.count.set_xalign(0.5)
        strip.add(self.count)
        self.header.add(strip)
        self.add(self.header)

        # On-screen workspaces stay visible even when their section is folded.
        self.members: dict[str, Row] = {}
        self.onscreen = box(True)
        # GTK gives an empty box a pixel to draw in. Keep its selection
        # corner off the next header until there is a selected row.
        self.onscreen.set_no_show_all(True)
        self.onscreen.set_margin_end(chrome.RIM)
        self.onscreen.connect_after("draw", chrome.selection_corner)
        self.add(self.onscreen)
        self.rows = box(True)
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_margin_end(chrome.RIM)
        self.scroll.set_propagate_natural_height(True)
        self.scroll.add(self.rows)
        self.pack_start(self.scroll, False, True, 0)
        self.show_all()
        self.set_no_show_all(True)
        self.visible_rows: list[Row] = []
        self.hidden_rows: list[Row] = []
        self.page: list[Row] = []
        if not top:
            # A branch label can arrive after the initial layout.
            self.rows.connect("size-allocate", self.fit)
        self.set_visible(name == "Active")
        self.header.connect("toggled", self.toggle)
        self.fold = Transition(self, self.resize)
        self.extent = 0
        self.connect("unmap", self.settle)
        self.toggle(self.header)

    def update_scrollbar(self) -> None:
        # Steppers impose a minimum height. Reserve them only after opening.
        opened = self.fold.tick is None and self.fold.value == 1 and bool(self.hidden_rows or self.page)
        self.scroll.set_policy(
            Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC if opened else Gtk.PolicyType.EXTERNAL
        )

    def toggle(self, button: Gtk.ToggleButton) -> None:
        opened = button.get_active()
        self.arrow.queue_draw()
        if self.limit and len(self.visible_rows) >= self.limit:
            # The last fixed row moves into the viewport. A saved scroll
            # offset would hide that workspace as soon as the section opens.
            if opened:
                self.scroll.get_vadjustment().set_value(0)
            self.arrange()
            self.settle()
            return
        if not self.hidden_rows or not self.get_mapped() or not enabled(self.catalogue):
            self.settle()
            return
        # Animate the visible viewport, never the full height of a long list.
        # A reversal keeps the same span and starts at the last painted height.
        if self.fold.tick is None:
            self.extent = self.opening_height() if opened else self.scroll.get_allocated_height()
        self.scroll.show()
        self.resize(self.fold.value)
        self.fold.play(float(opened), RESIZE, self.settle, curve=ease_in_out)
        self.update_scrollbar()

    def opening_height(self) -> int:
        natural = self.page_height() or self.rows.get_preferred_height()[1]
        # Active already occupies the spare space. Other sections can grow
        # only into the space left after reserving headers and fixed rows.
        container = self if self.name == "Active" else self.get_parent()
        assert container is not None
        available = container.get_allocated_height() - container.get_preferred_height()[0]
        return min(natural, max(1, available))

    def resize(self, fraction: float) -> None:
        self.scroll.set_max_content_height(round(self.extent * fraction))

    def settle(self, *_: object) -> None:
        self.fold.stop()
        opened = self.header.get_active()
        self.fold.value = float(opened)
        self.scroll.set_visible(opened)
        self.fit()
        self.update_scrollbar()

    def page_height(self) -> int:
        return sum(row.get_preferred_height()[1] for row in self.page)

    def fit(self, *allocation: object) -> None:
        if self.fold.tick is not None:
            return
        height = self.page_height() or -1
        if height != self.scroll.get_max_content_height():
            self.scroll.set_max_content_height(height)
            if allocation:
                # GTK ignores resize requests while it is allocating children.
                GLib.idle_add(self.scroll.queue_resize)

    def arrange(self) -> None:
        fixed, scrolling = self.visible_rows, self.hidden_rows
        if self.limit:
            # Count fixed rows towards the cap. If they fill every slot, let
            # the last slot scroll so even a one-row section remains usable.
            if self.header.get_active() and len(self.members) > self.limit:
                fixed = self.visible_rows[: self.limit - 1]
                scrolling = self.visible_rows[len(fixed) :] + self.hidden_rows
            slots = max(1, self.limit - len(fixed))
            self.page = scrolling[:slots] if len(scrolling) > slots else []
        for group, order in ((self.onscreen, fixed), (self.rows, scrolling)):
            if group.get_children() != order:
                for index, row in enumerate(order):
                    parent = row.get_parent()
                    if parent != group:
                        if isinstance(parent, Gtk.Box):
                            parent.remove(row)
                        group.add(row)
                    group.reorder_child(row, index)
        self.onscreen.set_visible(bool(fixed))
        if self.limit:
            self.fit()

    def sync(self, ui: Shell, tasks: dict[str, Task], animate: bool) -> None:
        for name in self.members.keys() - tasks.keys():
            self.members.pop(name).destroy()
        visible: list[Row] = []
        hidden: list[Row] = []
        for name, task in tasks.items():
            output = ui.visible.get(name)
            row = self.members.get(name)
            if row is None or row.snapshot != task:
                insets = row.insets if row else (0, 0)
                if row:
                    row.destroy()
                row = self.members[name] = Row(ui, task, insets)
                row.show_all()
            row.highlight(ui, output, task is ui.current, animate)
            (visible if output else hidden).append(row)
        if visible == self.visible_rows and hidden == self.hidden_rows:
            return
        if len(tasks) != len(self.visible_rows) + len(self.hidden_rows):
            self.set_visible(bool(tasks) or self.name == "Active")
            self.count.set_text(f"{len(tasks):02}")
        if self.limit and visible != self.visible_rows:
            self.scroll.get_vadjustment().set_value(0)
        self.visible_rows, self.hidden_rows = visible, hidden
        self.arrange()
        self.update_scrollbar()
