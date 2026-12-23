"""Momentary keyboard navigation. A digit always targets the displayed snapshot."""

from __future__ import annotations

from typing import TYPE_CHECKING

from atowm.model import Task
from atowm.session import outputs, sway
from atowm.session.panes import Pane, Tab, panes, select_tab, tabs
from atowm.theme import chrome
from atowm.ui.bindings import Gdk, GLib, Gtk, Layer
from atowm.ui.widgets import box, label, optical_label, set_class
from atowm.workspaces.guide_surface import GuideSurface
from atowm.workspaces.numbers import CornerNumber
from atowm.workspaces.rail import RailBody, footer

if TYPE_CHECKING:
    from atowm.session.shell import Shell
    from atowm.workspaces.activity import WorkspaceRow

ROW_INSET = 10


class Guide:
    def __init__(self, ui: Shell, kind: str) -> None:
        self.ui = ui
        self.kind = kind
        tree = sway.query("get_tree")
        self.targets: list[Task | Pane | Tab] = []
        path = sway.focus_path(tree)
        self.bounds = next((n["rect"] for n in path if n["type"] == "output"), {})
        display = ui.window.get_display()
        primary = outputs.leftmost(display) if kind == "workspaces" else ui.focused_monitor
        catalog = ui.workspaces()
        self.surfaces = {
            monitor: GuideSurface(
                ui,
                monitor,
                tree,
                path[-1] if path else tree,
                catalog,
                rail=kind == "workspaces" and monitor == primary,
            )
            for monitor in ui.bars.views
        }
        assert primary is not None
        self.window = self.surfaces[primary]
        if kind == "workspaces":
            self.targets.extend(catalog)
            self.initial = catalog.index(ui.current)
        else:
            items = self.window.panes if kind == "panes" else tabs(tree)
            self.targets.extend(items)
            self.initial = next((i for i, item in enumerate(items) if item.selected), 0)
        self.index = self.initial
        self.badges: list[CornerNumber] = []
        self.page: Gtk.Widget | None = None
        # Swallow input from the start of the hold. Sway still dispatches the
        # navigation bindings, but unrelated keystrokes cannot reach clients.
        win = self.window
        win.connect("key-press-event", self.cancel)
        Layer.set_keyboard_mode(win, Layer.KeyboardMode.EXCLUSIVE)
        self.draw()
        ui.notifications.previews.cover(win)
        for surface in self.surfaces.values():
            surface.reveal()
        # A disconnected keyboard can lose its release event.
        self.timeout = GLib.timeout_add_seconds(15, self.expire)

    @property
    def offset(self) -> int:
        return self.index // 9 * 9

    def badge(
        self, number: int, width: int = 48, height: int = 28, *, large: bool = False
    ) -> CornerNumber:
        badge = CornerNumber(self.ui.keys.badge(number), width, height, large=large)
        self.badges.append(badge)
        return badge

    def highlight(self) -> None:
        if self.kind == "workspaces":
            target = self.targets[self.index]
            assert isinstance(target, Task)
            self.window.identify(target, self.index)
            for surface in self.surfaces.values():
                surface.highlight(target)
        for index, badge in enumerate(self.badges, self.offset):
            frame = badge.get_parent() if self.kind == "workspaces" else badge
            assert frame is not None
            set_class(frame, "cursor", index == self.index)

    def draw(self) -> None:
        if self.page:
            self.page.destroy()
        self.badges.clear()
        page = self.targets[self.offset : self.offset + 9]
        if self.kind == "workspaces":
            rail = RailBody()
            self.page = rail
            self.window.overlay.add_overlay(rail)
            tasks = [t for t in page if isinstance(t, Task)]
            self.draw_workspaces(rail, tasks)
            self.window.clear_captions(rail.get_preferred_width()[1])
            numbers = {task.id: self.ui.keys.badge(n) for n, task in enumerate(tasks, 1)}
            for surface in self.surfaces.values():
                surface.number(numbers)
        else:
            canvas = Gtk.Fixed()
            self.page = canvas
            self.window.overlay.add_overlay(canvas)
            if self.kind == "tabs":
                self.draw_tabs(canvas, [t for t in page if isinstance(t, Tab)])
            else:
                for number, target in enumerate(page, 1):
                    assert isinstance(target, Pane)
                    badge = self.badge(number, 72, 44, large=True)
                    badge.place(
                        canvas,
                        min(target.right, self.bounds["width"]),
                        min(target.bottom, self.bounds["height"]),
                    )
            canvas.show_all()
        self.highlight()

    def draw_workspaces(self, rail: RailBody, page: list[Task]) -> None:
        rail.set_halign(Gtk.Align.START)
        details: list[Gtk.Widget] = []
        rows: list[WorkspaceRow] = []
        docked = False
        group = ""
        for number, target in enumerate(page, 1):
            if not docked and target.section not in ("Pinned", "Active"):
                rail.pack_start(box(), True, True, 0)
                docked = True
            first_in_group = group != target.section
            if first_in_group:
                group = target.section
                band = box(style="band")
                band.pack_start(optical_label(group.upper(), "section"), True, True, 0)
                total = sum(t.section == group for t in self.targets if isinstance(t, Task))
                count = optical_label(f"{total:02}", "count")
                count.set_xalign(0.5)
                band.add(count)
                rail.add_section(band, band)
            output = self.ui.output(target)
            row = box(spacing=10, style="selected" if output else "row")
            row.get_style_context().add_class("target")
            if output:
                if first_in_group:
                    row.connect_after("draw", chrome.selection_corner)
                self.ui.monitors.apply(row, output)
                if target is not self.ui.current:
                    row.get_style_context().add_class("secondary-output")
            content = self.ui.activity.content(target, live=False)
            # Preserve the normal project and timer positions. Clip only text
            # on lines where the number could cover the last few characters.
            _, headline, *extra = content.get_children()
            rows.append(content)
            details.extend(extra)
            for line in (headline, *extra):
                line.set_margin_end(18)
            row.pack_start(content, True, True, 0)
            target_row = self.badge(number, height=32).over(row)
            target_row.set_margin_end(chrome.RIM)
            rail.add(target_row)

        rail.show_all()
        if not rows:
            return
        monitor = Layer.get_monitor(self.window)
        height = monitor.get_geometry().height if monitor else 720

        def inset() -> int:
            # Divide free space equally above and below each row, up to the
            # sidebar's normal inset. Section headers already count toward height.
            return min(ROW_INSET, (height - rail.get_preferred_height()[1]) // (2 * len(rows)))

        # Leave unresolved branches out of this snapshot so a late Git result
        # cannot move a numbered target while the user is choosing it.
        padding = inset()
        for line in details:
            if padding < ROW_INSET or not line.get_visible():
                line.destroy()
        if padding < ROW_INSET:
            padding = inset()
        if padding < 4:
            # Keep every title and number. The top bar identifies the project.
            for content in rows:
                content.metadata.destroy()
            padding = max(0, inset())
        for content, badge in zip(rows, self.badges, strict=True):
            content.set_margin_top(padding)
            content.set_margin_bottom(padding)
            badge.digit.set_margin_bottom(padding)

        # Preserve the positions and detail of every numbered target.
        if hints := self.ui.rail.guide_hints:
            if not docked:
                rail.pack_start(Gtk.Box(visible=True), True, True, 0)
            legend = footer(None, hints)
            rail.add(legend)
            legend.show_all()
            if rail.get_preferred_height()[1] > height:
                legend.destroy()

    def draw_tabs(self, canvas: Gtk.Fixed, page: list[Tab]) -> None:
        if any(t.anchor is None for t in page):
            # Very narrow titles and scrolled-off tabs still need visible targets.
            listing = box(True, 4, "page")
            for i, tab in enumerate(page, 1):
                row = label(tab.title, "taskTitle" if tab.selected else "path", 34)
                row.set_margin_end(32)
                row.set_size_request(180, 26)
                listing.add(self.badge(i, 44, 22).over(row))
            canvas.put(
                listing,
                max(0, self.bounds["width"] // 2 - 130),
                max(0, self.bounds["height"] // 2 - 15 * len(page)),
            )
            return
        for i, tab in enumerate(page, 1):
            assert tab.anchor is not None
            right, bottom = tab.anchor
            self.badge(i, 44, 20).place(canvas, right - 1, bottom - 1)

    def browse(self, index: int) -> None:
        if not self.targets:
            return
        previous = self.offset
        index %= len(self.targets)
        self.index = index
        if previous != self.offset:
            self.draw()
        else:
            self.highlight()

    def select(self, number: int) -> None:
        if number == 0:
            next_page = self.offset + 9 if self.offset + 9 < len(self.targets) else 0
            self.browse(next_page if len(self.targets) > 9 else self.index)
            return
        index = self.offset + number - 1
        if index >= len(self.targets):
            return
        self.index = index
        self.confirm()

    def confirm(self) -> None:
        self.close()
        if not self.targets:
            return
        target = self.targets[self.index]
        if isinstance(target, Task):
            return self.ui.open(target)
        tree = sway.query("get_tree")
        if isinstance(target, Tab):
            return select_tab(tree, target)
        if any(p.window == target.window for p in panes(tree)):
            sway.command(f"[con_id={target.window}] focus")

    def release(self) -> None:
        # Holding and releasing without moving must leave focus alone.
        if self.index != self.initial:
            self.confirm()
        else:
            self.close()

    def cancel(self, _: Gtk.Window, event: Gdk.EventKey) -> bool:
        if event.keyval == Gdk.KEY_Escape:
            self.close()
        return True

    def expire(self) -> bool:
        keymap = Gdk.Keymap.get_for_display(self.window.get_display())
        if keymap.get_modifier_state() & Gdk.ModifierType.MOD4_MASK:
            return True
        self.close()
        return False

    def close(self) -> None:
        GLib.source_remove(self.timeout)
        for surface in self.surfaces.values():
            surface.destroy()
        self.ui.guide = None
        # Restore client focus before resolving a pane or tab against the tree.
        self.ui.window.get_display().sync()
