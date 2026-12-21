"""One mapped GTK window, even across VNC and SSH failures."""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING

import gi

from atowm_viewer import Target
from atowm_viewer.client import Tunnel, attach, request
from atowm_viewer.status import Pause, notify_ended, style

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
    def __init__(self, target: Target, session: str, name: str, desktop: str | None) -> None:
        self.target, self.session, self.name = target, session, name
        self.last_frame = 0.0
        self.probed = False
        self.resize_timer = 0
        self.last_size: tuple[int, int] | None = None
        self.quiet_until = 0.0
        self.ended = False
        self.tunnel: Tunnel | None = None
        self.online = False
        self.closing = False
        self.delay = 1
        self.starting = desktop is not None
        self.window = Gtk.Window(title=name, decorated=False)
        style(self.window)
        self.window.connect("destroy", self.destroyed)
        self.window.set_default_size(1024, 720)
        self.window.connect("delete-event", self.confirm)
        self.window.connect("key-press-event", self.key)
        self.keep = Gtk.Button(label="Cancel")
        self.keep.connect("clicked", self.cancel)
        self.quit_app = Gtk.Button(label="Close remote window")
        self.quit_app.connect("clicked", self.close_remote)
        self.detach = Gtk.Button(label="Disconnect")
        self.detach.set_tooltip_text("Leave the app running remotely")
        self.detach.connect("clicked", lambda _: self.window.destroy())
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
        self.pause.present(f"Opening {name}…", target.destination, self.detach, busy=True)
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
        if self.ended:
            if tunnel:
                tunnel.stop()
            return
        if tunnel is None:
            if self.starting:
                self.detach.set_label("Dismiss")
                self.detach.set_tooltip_text(None)
                self.pause.present(
                    f"Could not open {self.name}",
                    error or "The application ended before opening a window.",
                    self.detach,
                )
                self.window.disconnect_by_func(self.confirm)
            else:
                if time.monotonic() >= self.quiet_until:
                    notify_ended(self.name, self.target.destination)
                self.window.destroy()
            return
        self.tunnel = tunnel
        self.last_size = None
        if not self.display.open_fd(tunnel.stream.fileno()):
            self.disconnected()
            return
        tunnel.stream.detach()  # GtkVnc now owns the descriptor.
        GLib.timeout_add_seconds(15, self.handshake_timeout, tunnel)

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
        self.pause.clear()
        self.display.set_read_only(False)
        self.display.grab_focus()
        self.schedule_resize()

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
            self.freeze("Picture frozen", "Input paused until the picture returns.")
        return True

    def pause_input(self) -> None:
        # GtkVnc releases held modifiers on focus-out. A key-up that happens
        # during read-only mode would otherwise leave the guest key pressed.
        if self.display.has_focus():
            self.window.set_focus(None)
        self.display.set_read_only(True)

    def freeze(self, heading: str, detail: str) -> None:
        self.online = False
        self.pause_input()
        self.pause.present(heading, detail, self.detach, busy=True)

    def disconnected(self, *_: object) -> None:
        if not self.tunnel:
            return
        # An immediate exit in the focused viewer (including File → Quit)
        # is visible already. A freeze or a failed probe needs a notice.
        if self.online and self.window.is_active():
            self.quiet_until = time.monotonic() + 4
        self.tunnel.stop()
        self.tunnel = None
        self.last_frame = 0.0
        self.retry("Connection lost", interrupted=True)

    def retry(self, reason: str, interrupted: bool = False) -> None:
        if self.ended:
            return
        if not interrupted:
            self.quiet_until = 0.0
        self.freeze("Reconnecting…", f"{reason} · Retrying in {self.delay}s")
        GLib.timeout_add_seconds(self.delay, self.connect)
        self.delay = min(15, self.delay * 2)

    def key(self, _: Gtk.Window, event: Gdk.EventKey) -> bool:
        if self.online and self.pause.get_reveal_child() and event.keyval == Gdk.KEY_Escape:
            self.cancel()
            return True
        return False

    def confirm(self, *_: object) -> bool:
        if not self.online:
            # Never queue a close to be delivered to some future save dialog.
            self.detach.grab_focus()
            return True
        self.pause_input()
        if self.closing:
            self.keep.set_label("Back")
            self.pause.present(
                "Requesting close…", self.target.destination, self.keep, self.detach, busy=True
            )
        else:
            self.keep.set_label("Cancel")
            self.pause.present(
                "Close the remote window?",
                f"Disconnect to leave the app running on {self.target.destination}.",
                self.keep,
                self.detach,
                self.quit_app,
            )
        self.keep.grab_focus()
        return True

    def cancel(self, *_: object) -> None:
        if self.online:
            self.pause.clear()
            self.display.set_read_only(False)
            self.display.grab_focus()

    def close_remote(self, *_: object) -> None:
        if self.closing or not self.online:
            return
        self.closing = True
        self.quiet_until = time.monotonic() + 10
        self.cancel()  # Leave the app interactive for save prompts.

        def done(error: str = "") -> None:
            self.closing = False
            if not self.online:
                return
            if error:
                self.quiet_until = 0
                self.pause_input()
                self.keep.set_label("Back")
                self.pause.present("Close unconfirmed", error, self.keep, self.detach)
                self.keep.grab_focus()
            else:
                self.cancel()

        def worker() -> None:
            try:
                request(self.target, "close", session=self.session)
            except Exception as exc:
                GLib.idle_add(done, str(exc))
                return
            GLib.idle_add(done)

        threading.Thread(target=worker, daemon=True).start()


def view(uri: str, session: str, name: str, desktop: str | None) -> None:
    viewer = Viewer(Target.parse(uri), session, name, desktop)
    viewer.window.connect("destroy", lambda *_: Gtk.main_quit())
    Gtk.main()
