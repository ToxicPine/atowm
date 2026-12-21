"""One mapped GTK window, even across VNC and SSH failures."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

import gi

from atowm_viewer import Target
from atowm_viewer.client import Tunnel, attach, request

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk, Pango

if TYPE_CHECKING:
    import GtkVnc
else:
    gi.require_version("GtkVnc", "2.0")
    from gi.repository import GtkVnc


class Viewer:
    def __init__(self, target: Target, session: str, name: str, desktop: str | None) -> None:
        self.target, self.session = target, session
        self.tunnel: Tunnel | None = None
        self.online = False
        self.closing = False
        self.delay = 1
        self.starting = desktop is not None
        self.window = Gtk.Window(title=f"{name} · {target.destination}", decorated=False)
        self.window.set_default_size(1024, 720)
        self.window.connect("delete-event", self.confirm)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.window.add(body)
        bar = Gtk.Box(spacing=8)
        self.status = Gtk.Label(xalign=0, max_width_chars=64, single_line_mode=True)
        self.status.set_ellipsize(Pango.EllipsizeMode.END)
        self.report("Starting…" if desktop else "Connecting…")
        self.status.set_margin_start(10)
        bar.pack_start(self.status, True, True, 0)
        self.actions = Gtk.Box(spacing=4)
        self.keep = Gtk.Button(label="Cancel")
        self.keep.connect("clicked", self.cancel)
        self.actions.add(self.keep)
        self.quit_app = Gtk.Button(label="Close remote window")
        self.quit_app.connect("clicked", self.close_remote)
        self.actions.add(self.quit_app)
        bar.add(self.actions)
        self.detach = Gtk.Button(label="Disconnect")
        self.detach.set_tooltip_text("Leave the app running remotely")
        self.detach.connect("clicked", lambda _: self.window.destroy())
        bar.add(self.detach)
        body.add(bar)
        self.display = GtkVnc.Display()
        self.display.set_shared_flag(True)
        self.display.set_force_size(False)
        self.display.set_scaling(True)
        self.display.set_keep_aspect_ratio(True)
        self.display.set_allow_resize(True)
        self.display.connect("vnc-initialized", self.connected)
        self.display.connect("vnc-disconnected", self.disconnected)
        body.pack_start(self.display, True, True, 0)
        self.window.show_all()
        self.actions.hide()
        self.connect(desktop)

    def report(self, message: str) -> None:
        self.status.set_text(message)
        self.status.set_tooltip_text(message)

    def connect(self, desktop: str | None = None) -> None:
        def worker() -> None:
            # A lost start reply can mean success. Always probe the original ID,
            # never issue a second start, even if the first attempt timed out.
            error = ""
            if desktop:
                try:
                    request(
                        self.target,
                        "start",
                        session=self.session,
                        desktop=desktop,
                        path=self.target.path,
                    )
                except Exception as exc:
                    error = str(exc)
            try:
                tunnel = attach(self.target, self.session)
            except Exception as exc:
                GLib.idle_add(self.retry, str(exc))
                return
            GLib.idle_add(self.attached, tunnel, error)

        threading.Thread(target=worker, daemon=True).start()

    def attached(self, tunnel: Tunnel | None, error: str) -> None:
        if tunnel is None:
            if self.starting:
                self.report(error or "The application ended before opening a window.")
                self.window.disconnect_by_func(self.confirm)
            else:
                self.window.destroy()
            return
        self.tunnel = tunnel
        if not self.display.open_fd(tunnel.stream.fileno()):
            self.disconnected()
            return
        tunnel.stream.detach()  # GtkVnc now owns the descriptor.
        GLib.timeout_add_seconds(15, self.handshake_timeout, tunnel)

    def handshake_timeout(self, tunnel: Tunnel) -> None:
        if self.tunnel is tunnel and not self.online:
            self.display.close()

    def connected(self, *_: object) -> None:
        self.online = True
        self.starting = False
        self.delay = 1
        self.report(self.target.destination)
        self.display.grab_focus()

    def disconnected(self, *_: object) -> None:
        if self.tunnel:
            self.tunnel.stop()
            self.tunnel = None
        self.online = False
        self.actions.hide()
        self.retry("Connection lost")

    def retry(self, reason: str) -> None:
        self.report(f"{reason} · Retrying in {self.delay}s")
        GLib.timeout_add_seconds(self.delay, self.connect)
        self.delay = min(15, self.delay * 2)

    def confirm(self, *_: object) -> bool:
        if not self.online:
            # Never queue a close to be delivered to some future save dialog.
            self.report("Offline · Disconnect leaves any remote app running")
            self.detach.grab_focus()
        elif not self.closing:
            self.report("Close the focused remote window or leave it running?")
            self.actions.show()
            self.keep.grab_focus()
        return True

    def cancel(self, *_: object) -> None:
        self.actions.hide()
        self.report(self.target.destination)
        self.display.grab_focus()

    def close_remote(self, *_: object) -> None:
        if self.closing or not self.online:
            return
        self.closing = True
        self.actions.hide()
        self.report("Requesting close…")
        self.display.grab_focus()

        def done(message: str) -> None:
            self.closing = False
            if self.online:
                self.report(message)

        def worker() -> None:
            try:
                request(self.target, "close", session=self.session)
            except Exception as exc:
                GLib.idle_add(done, f"Close unconfirmed · {exc}")
                return
            GLib.idle_add(done, "Close requested · Check for a save dialog")

        threading.Thread(target=worker, daemon=True).start()


def view(uri: str, session: str, name: str, desktop: str | None) -> None:
    viewer = Viewer(Target.parse(uri), session, name, desktop)
    viewer.window.connect("destroy", lambda *_: Gtk.main_quit())
    try:
        Gtk.main()
    finally:
        if viewer.tunnel:
            viewer.tunnel.stop()
