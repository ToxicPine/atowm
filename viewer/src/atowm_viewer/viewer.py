"""One mapped GTK window, even across VNC and SSH failures."""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING, Literal

import gi

from atowm_viewer import Target
from atowm_viewer.client import Tunnel, attach, request
from atowm_viewer.reports import reports
from atowm_viewer.status import Pause, notify, style

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk

if TYPE_CHECKING:
    import GtkVnc
else:
    gi.require_version("GtkVnc", "2.0")
    from gi.repository import GtkVnc

PROBE_AFTER = 2
FREEZE_AFTER = 5
RECONNECT_AFTER = 12


class Viewer:
    def __init__(
        self, target: Target, session: str, name: str, desktop: str | None, local: str = ""
    ) -> None:
        self.local = local
        self.target, self.session, self.name = target, session, name
        self.last_frame = 0.0
        self.probed = False
        self.resize_timer = 0
        self.last_size: tuple[int, int] | None = None
        self.ended = False
        self.tunnel: Tunnel | None = None
        self.online = False
        self.close_state: Literal["none", "queued", "sending", "accepted", "awaiting_reply"] = "none"
        self.close_error = ""
        self.start_error = ""
        self.opening = f"Opening {name}"
        self.waiting = (self.opening, "")
        self.delay = 1
        self.starting = desktop is not None
        self.window = Gtk.Window(title=name, decorated=False)
        style(self.window)
        self.window.connect("destroy", self.destroyed)
        self.window.set_default_size(1024, 720)
        self.window.connect("delete-event", self.close_remote)
        self.window.connect("key-press-event", self.key)
        self.back = Gtk.Button()
        self.back.connect("clicked", self.dismiss_error)
        self.display = GtkVnc.Display()
        self.display.set_shared_flag(True)
        self.display.set_force_size(False)
        self.display.set_scaling(True)
        self.display.set_keep_aspect_ratio(True)
        self.display.set_depth(GtkVnc.DisplayDepthColor.FULL)
        self.display.set_lossy_encoding(False)
        self.display.set_smoothing(True)
        self.display.set_read_only(True)
        self.display.connect("size-allocate", self.schedule_resize)
        self.display.get_connection().connect("vnc-framebuffer-update", self.frame)
        self.display.connect("vnc-initialized", self.connected)
        self.display.connect("vnc-desktop-rename", self.rename)
        self.display.connect("vnc-disconnected", self.disconnected)
        overlay = Gtk.Overlay()
        overlay.add(self.display)
        self.pause = Pause()
        overlay.add_overlay(self.pause)
        self.window.add(overlay)
        self.window.show_all()
        self.show_wait()
        self.connect(desktop)

    def destroyed(self, *_: object) -> None:
        self.ended = True
        self.online = False
        if self.tunnel:
            self.tunnel.stop()
            self.tunnel = None

    def rename(self, *_: object) -> None:
        self.window.set_title(self.display.get_name() or self.name)

    def connect(self, desktop: str | None = None) -> None:
        if self.ended:
            return

        def worker() -> None:
            # A lost start reply can mean success. Always probe the original ID,
            # never issue a second start, even if the first attempt timed out.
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
                    self.start_error = str(exc)
            try:
                tunnel = attach(self.target, self.session, self.local)
            except Exception as exc:
                GLib.idle_add(self.retry, str(exc))
                return
            GLib.idle_add(self.attached, tunnel)

        threading.Thread(target=worker, daemon=True).start()

    def attached(self, tunnel: Tunnel | None) -> None:
        if self.ended:
            if tunnel:
                tunnel.stop()
            return
        if tunnel is None:
            # Attach and close use separate SSH connections. Remove the window
            # immediately, but let the bounded close request settle before notifying.
            if self.close_state == "sending":
                self.close_state = "awaiting_reply"
                self.window.hide()
            else:
                self.finish(self.close_state in ("queued", "accepted"))
            return
        self.start_error = ""
        self.tunnel = tunnel
        self.last_size = None
        if not self.display.open_fd(tunnel.stream.fileno()):
            self.disconnected()
            return
        tunnel.stream.detach()  # GtkVnc now owns the descriptor.
        GLib.timeout_add_seconds(15, self.handshake_timeout, tunnel)

    def finish(self, expected: bool) -> None:
        self.window.destroy()
        if expected:
            return
        if self.start_error:
            notify(f"Could not open {self.name} on {self.target.destination}", self.start_error)
        else:
            notify(
                "Remote window closed",
                f"{self.name} on {self.target.destination} is no longer running.",
            )

    def handshake_timeout(self, tunnel: Tunnel) -> None:
        if self.tunnel is tunnel and not self.last_frame:
            self.display.close()

    def connected(self, *_: object) -> None:
        # A successful handshake may still be followed by a stalled first frame.
        self.rename()
        GLib.timeout_add(500, self.watch, self.tunnel)

    def frame(self, *_: object) -> None:
        self.last_frame = time.monotonic()
        self.probed = False
        if self.online or not self.tunnel:
            return
        self.online = True
        self.starting = False
        self.delay = 1
        self.resume()
        self.schedule_resize()
        if self.close_state == "queued":
            self.close_remote()
        elif self.close_error:
            self.show_error()

    def schedule_resize(self, *_: object) -> None:
        # The widget may already be allocated when VNC connects. Coalesce drag
        # events and re-send the current allocation on the first frame, too.
        if self.online:
            if self.resize_timer:
                GLib.source_remove(self.resize_timer)
            self.resize_timer = GLib.timeout_add(250, self.resize)

    def resize(self) -> None:
        self.resize_timer = 0
        if not self.online:
            return
        size = self.display.get_allocated_width(), self.display.get_allocated_height()
        # A remote resize also queues a GTK allocation. Only a local change
        # should send another request, even with viewers on two computers.
        if min(size) <= 1 or size == self.last_size:
            return
        self.last_size = size
        if size != (self.display.get_width(), self.display.get_height()):
            self.display.get_connection().set_size(*size)

    def watch(self, tunnel: Tunnel) -> bool:
        if tunnel is not self.tunnel:
            return False
        if not self.last_frame:
            return True
        idle = time.monotonic() - self.last_frame
        if not self.probed and idle >= PROBE_AFTER:
            # Idle desktops legitimately send nothing. Request a single pixel
            # over the actual VNC stream before declaring the picture stale.
            self.probed = True
            self.display.get_connection().framebuffer_update_request(False, 0, 0, 1, 1)
        elif idle >= RECONNECT_AFTER:
            self.display.close()
            return False
        elif idle >= FREEZE_AFTER and self.online:
            self.freeze("Connection lost", "Input paused until the picture returns.")
        return True

    def pause_input(self) -> None:
        # GtkVnc releases held modifiers on focus-out. A key-up that happens
        # during read-only mode would otherwise leave the guest key pressed.
        if self.display.has_focus():
            self.window.set_focus(None)
        self.display.set_read_only(True)

    def freeze(self, heading: str, detail: str = "") -> None:
        self.online = False
        self.pause_input()
        self.waiting = heading, detail
        self.show_wait()

    def show_wait(self) -> None:
        if self.close_state == "queued":
            self.pause.present(
                "Waiting to close",
                f"The window will close when {self.target.destination} responds.",
                busy=True,
            )
        else:
            self.pause.present(*self.waiting, busy=True)

    def disconnected(self, *_: object) -> None:
        if not self.tunnel:
            return
        self.tunnel.stop()
        self.tunnel = None
        self.last_frame = 0.0
        self.retry("Connection lost")

    def retry(self, reason: str) -> None:
        if self.ended:
            return
        if self.starting and reason == "Waiting for remote display":
            self.delay = 1
            self.freeze(self.opening)
        else:
            self.freeze("Reconnecting")
        GLib.timeout_add_seconds(self.delay, self.connect)
        self.delay = min(15, self.delay * 2)

    def key(self, _: Gtk.Window, event: Gdk.EventKey) -> bool:
        if self.close_error and event.keyval == Gdk.KEY_Escape:
            self.dismiss_error()
            return True
        return False

    def resume(self) -> None:
        self.pause.clear()
        self.display.set_read_only(False)
        self.display.grab_focus()

    def dismiss_error(self, *_: object) -> None:
        self.close_error = ""
        if self.online:
            self.resume()

    def show_error(self) -> None:
        self.pause_input()
        self.back.set_label("Back")
        self.pause.present("Close unconfirmed", self.close_error, self.back)
        self.back.grab_focus()

    def close_remote(self, *_: object) -> bool:
        # One local delete means one ordinary guest close. Keep showing the
        # guest until it exits, since it can open a save dialog or veto closing.
        if self.ended or self.close_state in ("sending", "awaiting_reply"):
            return True
        self.close_error = ""
        if not self.online:
            self.close_state = "queued"
            self.show_wait()
            return True
        self.close_state = "sending"
        self.resume()

        def done(error: str = "", gone: bool = False, last_window: bool = True) -> None:
            if self.ended:
                return
            # Closing one of several windows doesn't explain a later loss of
            # the whole display. An accepted last-window close has no deadline.
            expected = not error and last_window
            if gone or self.close_state == "awaiting_reply":
                self.finish(gone or expected)
                return
            self.close_state = "accepted" if expected else "none"
            if error:
                # A lost reply might mean the app already received the request.
                # Never replay it into a save dialog on the next connection.
                self.close_error = error
                if self.online:
                    self.show_error()

        def worker() -> None:
            try:
                reply = request(self.target, "close", session=self.session)
                if reply["status"] not in ("ok", "gone"):
                    raise ValueError("Unexpected close response")
            except Exception as exc:
                GLib.idle_add(done, str(exc) or "The server did not confirm the close.")
                return
            GLib.idle_add(done, "", reply["status"] == "gone", reply.get("last_window", True))

        threading.Thread(target=worker, daemon=True).start()
        return True


def view(uri: str, session: str, name: str, desktop: str | None) -> None:
    with reports() as local:
        viewer = Viewer(Target.parse(uri), session, name, desktop, local)
        viewer.window.connect("destroy", lambda *_: Gtk.main_quit())
        Gtk.main()
