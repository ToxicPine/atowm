"""Momentary keyboard navigation. A digit always targets the displayed snapshot."""

from __future__ import annotations

from typing import TYPE_CHECKING

import cairo

from atowm.session import outputs, sway
from atowm.session.targets import Pane, Tab, Workspace, panes, select_tab, tabs, workspaces
from atowm.theme import BAR_HEIGHT
from atowm.ui.bindings import Gdk, GLib, Gtk, Layer
from atowm.ui.motion import Transition, enabled
from atowm.ui.numbers import CornerNumber
from atowm.ui.widgets import box, label, optical_label
from atowm.workspaces.rail import WIDTH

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
        self.desktop = next((n["rect"] for n in path if n["type"] == "workspace"), {})
        if kind == "panes":
            self.targets.extend(panes(ui, tree))
        elif kind == "tabs":
            self.targets.extend(tabs(ui, tree))
        else:
            self.targets.extend(workspaces(ui, tree))
        self.modifier_watch: int | None = None
        self.index = next((i for i, target in enumerate(self.targets[:9]) if target.selected), 0)
        self.badges: list[CornerNumber] = []
        win = self.window = Gtk.Window(decorated=False)
        win.set_name("guide")
        win.set_visual(win.get_screen().get_rgba_visual())
        Layer.init_for_window(win)
        Layer.set_namespace(win, "atowm-guide")
        outputs.place(
            win,
            outputs.leftmost(win.get_display())
            if kind == "workspaces"
            else outputs.focused(win.get_display()),
        )
        Layer.set_layer(win, Layer.Layer.OVERLAY)
        Layer.set_keyboard_mode(win, Layer.KeyboardMode.NONE)
        Layer.set_exclusive_zone(win, -1)
        for edge in (Layer.Edge.LEFT, Layer.Edge.TOP, Layer.Edge.BOTTOM, Layer.Edge.RIGHT):
            Layer.set_anchor(win, edge, True)
        self.draw()
        win.input_shape_combine_region(cairo.Region())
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
        for index, badge in enumerate(self.badges, self.offset):
            context = badge.get_style_context()
            if index == self.index:
                context.add_class("cursor")
            else:
                context.remove_class("cursor")

    def draw(self) -> None:
        win = self.window
        if old := win.get_child():
            old.destroy()
        self.badges.clear()
        page = self.targets[self.offset : self.offset + 9]
        overlay = Gtk.Overlay()
        win.add(overlay)
        canvas = Gtk.Fixed()
        overlay.add(canvas)
        if self.kind == "workspaces":
            rail = self.workspace_list([t for t in page if isinstance(t, Workspace)])
            overlay.add_overlay(rail)
            left = WIDTH
        else:
            # Leave the sidebar and status strip at normal contrast.
            left = max(0, self.desktop.get("x", 0) - self.bounds.get("x", 0))
            top = max(0, self.desktop.get("y", 0) - self.bounds.get("y", 0))
            shade = box(style="shade")
            shade.set_size_request(
                max(1, self.bounds.get("width", 1) - left), max(1, self.bounds.get("height", 1) - top)
            )
            canvas.put(shade, left, top)
            if self.modifier_watch is None and enabled(self.ui.catalogue):
                shade.set_opacity(0)
                Transition(shade, shade.set_opacity).play(1, 95)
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
        self.highlight()
        hint = self.hint(len(page))
        hint.set_halign(Gtk.Align.CENTER)
        overlay.add_overlay(hint)
        hint.show_all()
        self.place_hint(hint, left)
        if self.modifier_watch is None and enabled(self.ui.catalogue):
            hint.set_opacity(0)
            Transition(hint, hint.set_opacity).play(1, 115)
        win.show_all()

    def place_hint(self, hint: Gtk.Box, left: int) -> None:
        # Use the free space in the status strip without moving its contents.
        # A narrow output gets a floating legend instead.
        monitor = Layer.get_monitor(self.window)
        if monitor is not None and (bar := self.ui.bars.views.get(monitor)):
            origin = monitor.get_geometry().width - bar.window.get_allocated_width()
            name = bar.network.name
            start = max(left, origin + name.get_allocation().x + name.get_layout().get_pixel_size()[0])
            end = origin + bar.inbox.get_allocation().x
            if end - start >= hint.get_preferred_width()[1] + 24:
                hint.get_style_context().add_class("inline")
                hint.set_size_request(-1, bar.window.get_allocated_height())
                hint.set_valign(Gtk.Align.START)
                hint.set_margin_start(start)
                hint.set_margin_end(monitor.get_geometry().width - end)
                return
        hint.set_valign(Gtk.Align.END)
        if monitor is not None and monitor.get_geometry().width >= left + hint.get_preferred_width()[1]:
            hint.set_margin_start(left)

    def hint(self, count: int) -> Gtk.Box:
        hint = box(spacing=16, style="hint")
        if not count:
            message = {
                "workspaces": "No workspaces yet",
                "panes": "No visible panes",
                "tabs": "No other tabs in this tile",
            }
            hint.add(label(message[self.kind]))
            return hint
        keys = [("1" if count == 1 else f"1–{count}", "Focus")]
        if len(self.targets) > 9:
            keys.append(("0", f"Next page  {self.offset // 9 + 1}/{(len(self.targets) + 8) // 9}"))
        if len(self.targets) > 1:
            keys.append(("↑ ↓" if self.kind == "workspaces" else "← →", "Browse"))
            keys.append(("Enter", "Confirm"))
        keys.append(("Release Super", "Cancel"))
        for key, action in keys:
            pair = box(spacing=6)
            pair.add(optical_label(key, "combo"))
            pair.add(optical_label(action, "keys"))
            hint.add(pair)
        return hint

    def workspace_list(self, page: list[Workspace]) -> Gtk.Box:
        rail = box(True, style="rail")
        rail.set_size_request(WIDTH, -1)
        rail.set_halign(Gtk.Align.START)
        monitor = Layer.get_monitor(self.window)
        height = monitor.get_geometry().height if monitor else 720
        # Leave enough room for the branch and attention lines on tall displays.
        compact = BAR_HEIGHT * len({t.group for t in page}) + 90 * len(page) > height
        if compact:
            rail.get_style_context().add_class("compact")
        docked = False
        group = ""
        for number, target in enumerate(page, 1):
            if not docked and target.group not in ("Pinned", "Active"):
                rail.pack_start(box(), True, True, 0)
                docked = True
            if group != target.group:
                group = target.group
                band = box(style="band")
                band.pack_start(optical_label(group.upper(), "section"), True, True, 0)
                total = sum(t.group == group for t in self.targets if isinstance(t, Workspace))
                band.add(optical_label(f"{total:02}", "count"))
                rail.add(band)
            row = box(spacing=10, style="selected" if target.output else "row")
            row.get_style_context().add_class("target")
            if target.output:
                self.ui.monitors.apply(row, target.output)
                if not target.selected:
                    row.get_style_context().add_class("secondary-output")
            content = target.content(self.ui, compact=compact)
            # Preserve the normal project and timer positions. Clip only text
            # on lines where the number could cover the last few characters.
            for line in content.get_children()[1:]:
                line.set_margin_end(18)
            row.pack_start(content, True, True, 0)
            rail.add(self.badge(number).over(row))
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
        # An additional key cancels Sway's pending --release binding. Watch
        # Super after navigation, without taking focus for a simple hold.
        if self.modifier_watch is None:
            keymap = Gdk.Keymap.get_for_display(self.window.get_display())
            self.modifier_watch = keymap.connect("state-changed", self.modifiers)
            self.window.connect("key-press-event", self.cancel)
            self.window.connect("focus-in-event", self.check_release)
            Layer.set_keyboard_mode(self.window, Layer.KeyboardMode.EXCLUSIVE)
        if not self.targets:
            return
        previous = self.offset
        self.index = index % len(self.targets)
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
            self.browse(self.index)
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

    def check_release(self, *_: object) -> bool:
        # A fast key-up can precede Wayland's keyboard handoff. Check the
        # initial modifier state once GTK has processed the enter events.
        GLib.idle_add(self.modifiers, Gdk.Keymap.get_for_display(self.window.get_display()))
        return False

    def modifiers(self, keymap: Gdk.Keymap) -> None:
        if self.ui.guide is self and not keymap.get_modifier_state() & Gdk.ModifierType.MOD4_MASK:
            self.close()

    def cancel(self, _: Gtk.Window, event: Gdk.EventKey) -> bool:
        if event.keyval == Gdk.KEY_Escape:
            self.close()
        return True

    def expire(self) -> bool:
        self.close()
        return False

    def close(self) -> None:
        if self.modifier_watch is not None:
            Gdk.Keymap.get_for_display(self.window.get_display()).disconnect(self.modifier_watch)
        GLib.source_remove(self.timeout)
        self.window.destroy()
        self.ui.guide = None
        if self.modifier_watch is not None:
            # Sway has no focused client while a layer owns the keyboard.
            # Finish unmapping before a selection or the next guide queries it.
            self.ui.window.get_display().sync()
