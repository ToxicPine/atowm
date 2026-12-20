"""Momentary keyboard navigation. A digit always targets the displayed snapshot."""

from __future__ import annotations

from typing import TYPE_CHECKING

from atowm.session import outputs, sway
from atowm.session.targets import Pane, Tab, Workspace, panes, select_tab, tabs, workspaces
from atowm.theme import BAR_HEIGHT, chrome
from atowm.ui.bindings import Gdk, GLib, Gtk, Layer
from atowm.ui.guide_surface import GuideSurface
from atowm.ui.numbers import CornerNumber
from atowm.ui.widgets import box, label, optical_label
from atowm.workspaces.rail import RailBody

if TYPE_CHECKING:
    from atowm.session.shell import Shell


class Guide:
    def __init__(self, ui: Shell, kind: str) -> None:
        self.ui = ui
        self.kind = kind
        tree = sway.query("get_tree")
        self.targets: list[Workspace | Pane | Tab] = []
        path = sway.focus_path(tree)
        self.bounds = next((n["rect"] for n in path if n["type"] == "output"), {})
        display = ui.window.get_display()
        primary = outputs.leftmost(display) if kind == "workspaces" else outputs.focused(display)
        catalog = workspaces(ui, tree)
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
        if kind == "panes":
            self.targets.extend(self.window.panes)
        elif kind == "tabs":
            self.targets.extend(tabs(ui, tree))
        else:
            self.targets.extend(catalog)
        self.index = next((i for i, target in enumerate(self.targets) if target.selected), 0)
        self.moved = False
        self.badges: list[CornerNumber] = []
        self.page: Gtk.Widget | None = None
        # Swallow input from the start of the hold. Sway still dispatches the
        # navigation bindings, but unrelated keystrokes cannot reach clients.
        win = self.window
        win.connect("key-press-event", self.cancel)
        Layer.set_keyboard_mode(win, Layer.KeyboardMode.EXCLUSIVE)
        self.draw()
        for surface in self.surfaces.values():
            surface.show_all()
        # A disconnected keyboard can lose its release event.
        self.timeout = GLib.timeout_add_seconds(15, self.expire)

    @property
    def offset(self) -> int:
        return self.index // 9 * 9

    def badge(
        self, number: int, width: int = 48, height: int = 28, *, large: bool = False
    ) -> CornerNumber:
        badge = CornerNumber(number, width, height, large=large)
        self.badges.append(badge)
        return badge

    def highlight(self) -> None:
        if self.kind == "workspaces":
            if self.targets:
                target = self.targets[self.index]
                assert isinstance(target, Workspace)
                self.window.identify(target.task, target.title, self.index)
            else:
                self.window.identify(None, "No workspaces yet")
        for index, badge in enumerate(self.badges, self.offset):
            frame = badge.get_parent() if self.kind == "workspaces" else badge
            assert frame is not None
            context = frame.get_style_context()
            if index == self.index:
                context.add_class("cursor")
            else:
                context.remove_class("cursor")

    def draw(self) -> None:
        if self.page:
            self.page.destroy()
        self.badges.clear()
        page = self.targets[self.offset : self.offset + 9]
        if self.kind == "workspaces":
            self.page = self.workspace_list([t for t in page if isinstance(t, Workspace)])
        else:
            canvas = Gtk.Fixed()
            self.page = canvas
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
        self.window.overlay.add_overlay(self.page)
        self.highlight()
        self.page.show_all()

    def workspace_list(self, page: list[Workspace]) -> Gtk.Box:
        rail = RailBody()
        rail.set_halign(Gtk.Align.START)
        monitor = Layer.get_monitor(self.window)
        height = monitor.get_geometry().height if monitor else 720
        # Leave enough room for the branch and attention lines on tall displays.
        compact = chrome.LIP + BAR_HEIGHT * len({t.group for t in page}) + 90 * len(page) > height
        if compact:
            rail.get_style_context().add_class("compact")
        docked = False
        group = ""
        for number, target in enumerate(page, 1):
            if not docked and target.group not in ("Pinned", "Active"):
                rail.pack_start(box(), True, True, 0)
                docked = True
            first_in_group = group != target.group
            if first_in_group:
                group = target.group
                band = box(style="band")
                band.pack_start(optical_label(group.upper(), "section"), True, True, 0)
                total = sum(t.group == group for t in self.targets if isinstance(t, Workspace))
                count = optical_label(f"{total:02}", "count")
                count.set_xalign(0.5)
                band.add(count)
                rail.add_section(band, band)
            row = box(spacing=10, style="selected" if target.output else "row")
            row.get_style_context().add_class("target")
            if target.output:
                if first_in_group:
                    row.connect_after("draw", chrome.selection_corner)
                self.ui.monitors.apply(row, target.output)
                if not target.selected:
                    row.get_style_context().add_class("secondary-output")
            content = target.content(self.ui, compact=compact)
            # Preserve the normal project and timer positions. Clip only text
            # on lines where the number could cover the last few characters.
            for line in content.get_children()[1:]:
                line.set_margin_end(18)
            row.pack_start(content, True, True, 0)
            target_row = self.badge(number).over(row)
            target_row.set_margin_end(chrome.RIM)
            rail.add(target_row)
        return rail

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
        self.moved = self.moved or index != self.index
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
        if isinstance(target, Workspace):
            return target.focus(self.ui)
        tree = sway.query("get_tree")
        if isinstance(target, Tab):
            return select_tab(self.ui, tree, target)
        if not any(p.window == target.window and p.tile == target.tile for p in panes(self.ui, tree)):
            return
        sway.command(f"[con_id={target.window}] focus")
        if target.tile and self.ui.current:
            view = self.ui.views[self.ui.current.id]
            view.focus = view.visible.find(target.tile)
            self.ui.agents[self.ui.current.id].refocus()

    def release(self) -> None:
        # Just looking must never launch a dormant workspace.
        if self.moved and not self.targets[self.index].selected:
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
