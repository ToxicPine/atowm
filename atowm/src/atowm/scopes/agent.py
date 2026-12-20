"""Optional multi-seat viewer. Each tab has a private compositor."""

from __future__ import annotations

import shlex
import socket
import sys
from concurrent.futures import Future
from typing import TYPE_CHECKING

from atowm.model import DEFAULT_TERMINAL, App, Split, Task, Tile, View
from atowm.scopes.desktop import Desktop
from atowm.ui.bindings import Gdk, GLib, Gtk, GtkVnc, GVnc
from atowm.ui.motion import enabled
from atowm.ui.overlay import Overlay
from atowm.ui.widgets import box, button, label, picker

if TYPE_CHECKING:
    from atowm.session.shell import Shell


class AgentWindow:
    def __init__(self, owner: Shell, task: Task) -> None:
        self.owner = owner
        self.current = task
        self.control, self.runtime, self.pool = owner.control, owner.runtime, owner.pool
        self.desktops, self.views = owner.desktops, owner.views
        self.tab_buttons: dict[str, tuple[Gtk.ScrolledWindow, Gtk.Button]] = {}
        self.screens: dict[str, GtkVnc.Display] = {}
        self.pending_sizes: dict[GtkVnc.Display, tuple[int, int]] = {}
        self.errors: dict[str, str] = {}
        self.scopes: dict[str, Tile] = {}
        self.window = Gtk.Window(title=task.title)
        self.window.set_default_size(900, 600)
        self.window.connect("key-press-event", self.shortcut)
        self.window.connect("delete-event", self.close)
        # Keep inactive displays realized so GTK-VNC can still receive damage.
        self.stage, self.parking = box(True), box()
        pages = Gtk.Stack()
        pages.set_homogeneous(False)
        pages.add_named(self.stage, "stage")
        pages.add_named(self.parking, "parking")
        self.window.add(pages)
        view = self.views[task.id] = View()
        self.launch(task, view.root, task.command)
        self.window.show_all()
        self.monitor_id = GLib.timeout_add(900, self.monitor)

    def close(self, *_: object) -> bool:
        if not self.dialog("Close all applications in this window? Unsaved work may be lost.", True):
            return True
        self.dispose()
        self.owner.sidebar()
        return False

    def dispose(self) -> list[Future[None]]:
        GLib.source_remove(self.monitor_id)
        task = self.current
        stopping: list[Future[None]] = []
        for app in self.views.pop(task.id).root.apps():
            if future := self.stop_app(app):
                stopping.append(future)
        self.owner.agents.pop(task.id)
        return stopping

    def launch(
        self,
        task: Task,
        tile: Tile,
        argv: list[str],
        axis: str | None = None,
        workspace: bool = False,
        background: bool = False,
    ) -> dict[str, str]:
        view = self.views[task.id]
        app = App(argv)
        previous = tile.selected
        dest = tile.add(app, axis)
        if background and not axis:
            tile.selected = previous
        if not background:
            view.focus = dest
        scope = view.root if workspace else dest
        self.start(task, scope, app)
        self.render()
        return {"app": app.id, "tile": dest.id}

    def start(self, task: Task, scope: Tile, app: App) -> None:
        variables = self.control.grant(task, self.views[task.id], scope, app, controller=not self.scopes)
        self.scopes[app.id] = scope
        desktop = Desktop(self.runtime, task.cwd, app.command, variables)
        self.desktops[app.id] = desktop
        future = self.pool.submit(desktop.start)
        future.add_done_callback(lambda f: GLib.idle_add(self.connected, task, app, desktop, f))

    def connected(
        self, task: Task, app: App, desktop: Desktop, future: Future[None] | None = None
    ) -> None:
        if desktop is not self.desktops.get(app.id):
            return
        try:
            if future:
                future.result()
            screen = GtkVnc.Display.new()
            screen.set_force_size(False)
            screen.connect("map", self.refresh_screen)
            screen.set_scaling(True)
            screen.connect("vnc-initialized", self.initialized)
            screen.connect("size-allocate", self.resize, desktop)
            screen.set_keyboard_grab(False)
            screen.set_pointer_grab(False)
            screen.set_pointer_local(True)
            screen.connect("focus-in-event", lambda *_: self.focus_app(task, app))
            screen.connect("button-press-event", lambda s, _: s.grab_focus() or False)
            screen.connect("vnc-error", lambda _, text: print("RFB:", text, file=sys.stderr))
            screen.connect(
                "vnc-disconnected", lambda s: GLib.idle_add(self.disconnected, task, app, desktop, s)
            )
            with socket.socket(socket.AF_UNIX) as sock:
                sock.connect(str(desktop.rfb))
                if not screen.open_fd(sock.detach()):
                    raise RuntimeError("Cannot connect to display")
            self.screens[app.id] = screen
        except Exception as e:
            if future is None and desktop.app.poll() is None:
                self.errors[app.id] = f"Display unavailable: {e}"
                if task == self.current:
                    self.render()
                return
            self.failed(task, app, desktop, str(e))
            return
        view = self.views[task.id]
        if task == self.current and any(
            t.current is app and self.is_visible(view.visible, t) for t in view.visible.tiles()
        ):
            self.render()
        else:
            self.park(screen)

    def disconnected(self, task: Task, app: App, desktop: Desktop, screen: GtkVnc.Display) -> None:
        if self.screens.get(app.id) is not screen:
            return
        self.screens.pop(app.id)
        self.pending_sizes.pop(screen, None)
        screen.destroy()
        if desktop.app.poll() is not None or desktop.processes[0].poll() is not None:
            self.failed(task, app, desktop, "Application or compositor exited")
            return
        # The viewer is disposable. Preserve the running application and its grant.
        GLib.timeout_add(300, self.connected, task, app, desktop)

    @staticmethod
    def refresh_screen(screen: GtkVnc.Display) -> None:
        if screen.get_connection().is_initialized():
            screen.request_update()

    @staticmethod
    def initialized(screen: GtkVnc.Display) -> None:
        # No network hop. Avoid compressed frames and extended desktop
        # negotiation during rapid layout changes. Sway owns output sizing.
        enc = GVnc.ConnectionEncoding

        # GtkVnc advertises physical scan codes during its initial handshake.
        # Select key symbols after that reply so host keymaps apply here too.
        def first_frame(conn: GVnc.Connection, *_: object) -> None:
            conn.disconnect(handler)
            conn.set_encodings([enc.RAW, enc.DESKTOP_RESIZE, enc.RICH_CURSOR])

        handler = screen.get_connection().connect("vnc-framebuffer-update", first_frame)

    def resize(self, screen: GtkVnc.Display, rect: Gdk.Rectangle, desktop: Desktop) -> None:
        size = max(160, rect.width), max(100, rect.height)
        if self.pending_sizes.get(screen) == size:
            return
        self.pending_sizes[screen] = size

        def apply() -> bool:
            if (
                screen.get_mapped()
                and size == self.pending_sizes.get(screen)
                and not desktop.stopped.is_set()
            ):
                self.pool.submit(desktop.resize, size[0], size[1])
            return False

        GLib.timeout_add(180, apply)

    def park(self, screen: GtkVnc.Display) -> None:
        self.parking.add(screen)
        screen.realize()

    def focus_app(self, task: Task, app: App) -> bool:
        view = self.views.get(task.id)
        if view:
            for tile in view.visible.tiles():
                if tile.current is app:
                    view.focus = tile
                    break
        return False

    def monitor(self) -> bool:
        task = self.current
        for app in self.views[task.id].root.apps():
            d = self.desktops.get(app.id)
            if d and app.id in self.screens and d.app.poll() is not None:
                self.failed(task, app, d, f"Application exited  ·  {d.app.returncode}")
        return True

    def failed(self, task: Task, app: App, desktop: Desktop, message: str) -> None:
        if self.desktops.get(app.id) is desktop:
            print(
                f"atowm: {app.label} ({app.id}): {message}; "
                f"processes {[p.poll() for p in desktop.processes]}",
                file=sys.stderr,
            )
            self.errors[app.id] = message
            self.stop_app(app)
            if task == self.current:
                self.render()

    def stop_app(self, app: App) -> Future[None] | None:
        self.control.revoke(app)
        desktop = self.desktops.pop(app.id, None)
        screen = self.screens.pop(app.id, None)
        if screen:
            self.pending_sizes.pop(screen, None)
            screen.close()
            screen.destroy()
        if desktop:
            return self.pool.submit(desktop.stop)
        return None

    def dialog(self, text: str, confirm: bool = False) -> bool:
        d = Gtk.MessageDialog(
            transient_for=self.window,
            modal=True,
            text=text,
            buttons=Gtk.ButtonsType.OK_CANCEL if confirm else Gtk.ButtonsType.OK,
        )
        result = d.run()
        d.destroy()
        return result == Gtk.ResponseType.OK

    def render(self) -> None:
        self.tab_buttons.clear()
        for screen in self.screens.values():
            if isinstance(parent := screen.get_parent(), Gtk.Container):
                parent.remove(screen)
        for w in self.stage.get_children():
            w.destroy()
        task = self.current
        view = self.views[task.id]
        self.stage.pack_start(self.tile(task, view, view.visible), True, True, 0)
        self.stage.show_all()
        for screen in self.screens.values():
            if not screen.get_parent():
                self.park(screen)
        self.refocus()

    def refocus(self) -> None:
        view = self.views[self.current.id]
        tile = view.focus
        if not self.is_visible(view.visible, tile):
            tile = view.visible
        while isinstance(tile.current, Split):
            tile = tile.current.left
        view.focus = tile
        if tile.current and tile.current.id in self.screens:
            self.screens[tile.current.id].grab_focus()

    def is_visible(self, root: Tile, tile: Tile) -> bool:
        tab = root.current
        return root == tile or (
            isinstance(tab, Split)
            and (self.is_visible(tab.left, tile) or self.is_visible(tab.right, tile))
        )

    def show_launcher(self, anchor: Gtk.Widget, tile: Tile, axis: str | None) -> None:
        ui = self.owner
        window = anchor.get_window()
        if window is None or ui.prompt or ui.form or ui.help:
            return
        ui.notifications.previews.hide()
        title = "Split tile" if axis else "New tab"
        monitor = anchor.get_display().get_monitor_at_window(window)
        popup = ui.prompt = Overlay(ui, title, "atowm-launch", 420, ui.clear_prompt, monitor)
        # The tile can disappear while a background application is running.
        handler = anchor.connect("destroy", popup.dismiss)

        def disconnect(_: Gtk.Window) -> None:
            if anchor.handler_is_connected(handler):
                anchor.disconnect(handler)

        popup.window.connect("destroy", disconnect)
        body = box(True, 10, "fields")
        popup.body.add(body)
        entry = Gtk.Entry(text=DEFAULT_TERMINAL)
        body.add(label("APPLICATION AND ARGUMENTS", "field"))
        body.add(entry)
        scope = picker([("tile", "Control this tile"), ("workspace", "Control workspace")])
        body.add(scope)
        error = label("", "attention")
        reveal = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN)
        reveal.set_transition_duration(150 if enabled(ui.catalogue) else 0)
        reveal.add(error)
        body.add(reveal)

        def launch(_: Gtk.Widget) -> None:
            if popup.closing:
                return
            try:
                argv = shlex.split(entry.get_text())
                if not argv:
                    raise ValueError("Enter an application command")
                self.launch(
                    self.current, tile, argv, axis, workspace=scope.get_active_id() == "workspace"
                )
                popup.dismiss()
            except ValueError as e:
                error.set_text(str(e))
                reveal.set_reveal_child(True)

        def submit(widget: Gtk.Entry, event: Gdk.EventKey) -> bool:
            if event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
                return widget.activate()
            return False

        entry.connect("key-press-event", submit)
        entry.connect("activate", launch)
        entry.connect("changed", lambda _: reveal.set_reveal_child(False))
        footer = box(style="actions")
        footer.pack_start(label("Esc   Cancel", "keys"), True, True, 0)
        footer.add(button("Launch   ↵", launch, style="primary"))
        popup.body.add(footer)
        popup.show(entry)
        entry.select_region(0, -1)

    def tile(self, task: Task, view: View, tile: Tile) -> Gtk.Box:
        frame = box(True, style="tile")
        bar = box(spacing=2, style="tabs")
        tabs = box(spacing=2)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.NEVER)
        scroll.add(tabs)
        bar.pack_start(scroll, True, True, 0)
        for i, tab in enumerate(tile.tabs):
            tab_button = button(
                tab.label,
                lambda _, n=i: self.select(tile, n),
                "Select tab",
                "tabOn" if i == tile.selected else "tab",
            )
            tabs.add(tab_button)
            if len(tile.tabs) > 1:
                self.tab_buttons[tab.id] = scroll, tab_button
            if i == tile.selected:
                tab_button.connect(
                    "size-allocate", lambda w, a: scroll.get_hadjustment().clamp_page(a.x, a.x + a.width)
                )
        if tile is view.visible:
            if len(view.stack) > 1:
                bar.add(button("↙", lambda _: self.back(), "Restore  ·  Ctrl Alt Escape"))
            bar.add(button("+", lambda b: self.show_launcher(b, view.focus, None), "New tab"))
            for axis, icon in (("horizontal", "◫"), ("vertical", "⊟")):
                bar.add(
                    button(icon, lambda b, a=axis: self.show_launcher(b, view.focus, a), "Split " + axis)
                )
        if len(tile.tabs) > 1 or tile is view.visible:
            if tile is view.visible and isinstance(tile.current, Split):
                bar.add(button("↗", lambda _: self.expand(view.focus), "Expand focused pane"))
            if tile.tabs:
                bar.add(button("×", lambda _: self.close_tab(tile), "Close tab and its contents"))
            frame.add(bar)
        else:
            bar.destroy()
        content: Gtk.Widget
        tab = tile.current
        if isinstance(tab, Split):
            pane = Gtk.Paned(
                orientation=Gtk.Orientation.HORIZONTAL
                if tab.axis == "horizontal"
                else Gtk.Orientation.VERTICAL
            )
            pane.pack1(self.tile(task, view, tab.left), True, True)
            pane.pack2(self.tile(task, view, tab.right), True, True)
            self.divider(pane, tab)
            content = pane
        elif tab and tab.id in self.screens:
            content = self.screens[tab.id]
        else:
            content = box(True, 10)
            content.set_halign(Gtk.Align.CENTER)
            content.set_valign(Gtk.Align.CENTER)
            if not tab:
                content.add(button("Launch application", lambda b: self.show_launcher(b, tile, None)))
            elif tab.id in self.errors:
                content.add(label(self.errors[tab.id], "muted", 44))
                action = "Reconnect" if tab.id in self.desktops else "Restart"
                content.add(button(action, lambda _: self.restart(task, tab), style="primary"))
            else:
                content.add(label("Starting " + tab.label + "…", "muted"))
        frame.pack_start(content, True, True, 0)
        return frame

    @staticmethod
    def divider(pane: Gtk.Paned, split: Split) -> None:
        size = 0

        def allocate(_: Gtk.Paned, rect: Gdk.Rectangle) -> None:
            nonlocal size
            span = rect.width if split.axis == "horizontal" else rect.height
            if span > 1 and span != size:
                size = span
                pane.set_position(round(size * split.ratio))

        def changed(*_: object) -> None:
            if size > 1:
                split.ratio = max(0.05, min(0.95, pane.get_position() / size))

        pane.connect("size-allocate", allocate)
        pane.connect("notify::position", changed)

    def restart(self, task: Task, app: App) -> None:
        self.errors.pop(app.id)
        if app.id in self.desktops:
            self.connected(task, app, self.desktops[app.id])
            return
        self.start(task, self.scopes[app.id], app)
        self.render()

    def close_tab(self, tile: Tile) -> None:
        if not self.dialog("Close this tab and all its applications? Unsaved work may be lost.", True):
            return
        for app in tile.remove(tile.selected):
            self.stop_app(app)
            self.errors.pop(app.id, None)
            self.scopes.pop(app.id, None)
        self.views[self.current.id].focus = tile
        self.render()

    def select(self, tile: Tile, index: int) -> None:
        tile.selected = index
        self.views[self.current.id].focus = tile
        self.render()

    def expand(self, tile: Tile) -> None:
        self.views[self.current.id].expand(tile)
        self.render()

    def back(self) -> None:
        view = self.views[self.current.id]
        view.back()
        self.render()

    def shortcut(self, _: Gtk.Window, event: Gdk.EventKey) -> bool:
        mods = Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.MOD1_MASK
        if event.state & mods != mods:
            return False
        key = Gdk.keyval_name(event.keyval)
        tile = self.views[self.current.id].focus
        if key == "Escape":
            self.back()
        elif key == "f":
            self.expand(tile)
        elif key in ("t", "h", "v"):
            self.launch(
                self.current, tile, [DEFAULT_TERMINAL], {"h": "horizontal", "v": "vertical"}.get(key)
            )
        elif key in ("bracketleft", "bracketright"):
            if group := self.views[self.current.id].tab_group():
                self.select(
                    group, (group.selected + (1 if key == "bracketright" else -1)) % len(group.tabs)
                )
        elif key == "q" and tile.tabs:
            self.close_tab(tile)
        else:
            return False
        return True
