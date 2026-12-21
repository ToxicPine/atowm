"""One mapped GTK window, even across VNC and SSH failures."""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING

import gi

from atowm_viewer import Target, client
from atowm_viewer.client import CloseResult, DisplayPending, Tunnel
from atowm_viewer.lifecycle import Lifecycle, Unconfirmed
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
        self.tunnel: Tunnel | None = None
        self.state = Lifecycle(starting=desktop is not None)
        self.start_error = ""
        self.window = Gtk.Window(title=name, decorated=False)
        style(self.window)
        self.window.connect("destroy", self.destroyed)
        self.window.set_default_size(1024, 720)
        self.window.connect("delete-event", self.close_remote)
        self.window.connect("key-press-event", self.key)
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
        self.pause.back.connect("clicked", self.dismiss_error)
        overlay.add_overlay(self.pause)
        self.window.add(overlay)
        self.window.show_all()
        self.sync()
        self.connect(desktop)

    @property
    def online(self) -> bool:
        return self.state.phase == "live"

    @property
    def ended(self) -> bool:
        return self.state.phase == "ended"

    def destroyed(self, *_: object) -> None:
        self.state.phase = "ended"
        if self.tunnel:
            self.tunnel.stop()
            self.tunnel = None

    def rename(self, *_: object) -> None:
        self.window.set_title(self.display.get_name() or self.name)

    def connect(self, desktop: str | None = None) -> None:
        if self.ended:
            return

        def worker() -> None:
            # A lost start reply can mean success. Probe the original ID,
            # never issue a second start, even if the first attempt timed out.
            error = ""
            if desktop:
                try:
                    client.request(
                        self.target,
                        "start",
                        session=self.session,
                        desktop=desktop,
                        path=self.target.path,
                    )
                except client.Rejected as exc:
                    # The remote explicitly declined. There is nothing to reattach.
                    GLib.idle_add(self.attached, None, str(exc))
                    return
                except Exception as exc:
                    error = str(exc) or "The server did not confirm the launch."
            try:
                tunnel = client.attach(self.target, self.session, self.local)
            except Exception as exc:
                GLib.idle_add(self.retry, isinstance(exc, DisplayPending), error)
                return
            GLib.idle_add(self.attached, tunnel, error)

        threading.Thread(target=worker, daemon=True).start()

    def attached(self, tunnel: Tunnel | None, error: str = "") -> None:
        if self.ended:
            if tunnel:
                tunnel.stop()
            return
        if tunnel is None:
            self.start_error = error or self.start_error
            self.state.phase = "gone"
            self.sync()
            return
        self.start_error = ""
        self.tunnel = tunnel
        self.last_size = None
        if not self.display.open_fd(tunnel.stream.fileno()):
            self.disconnected()
            return
        tunnel.stream.detach()  # GtkVnc now owns the descriptor.
        GLib.timeout_add_seconds(15, self.handshake_timeout, tunnel)

    def finish(self) -> None:
        self.window.destroy()
        if self.state.expected:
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
        if self.tunnel:
            GLib.timeout_add(500, self.watch, self.tunnel)

    def frame(self, *_: object) -> None:
        if not self.tunnel:
            return
        self.last_frame = time.monotonic()
        self.probed = False
        if not self.online:
            self.state.live()
            self.schedule_resize()
            self.sync()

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
            self.state.phase = "frozen"
            self.sync()
        return True

    def pause_input(self) -> None:
        # GtkVnc releases held modifiers on focus-out. A key-up that happens
        # during read-only mode would otherwise leave the guest key pressed.
        if self.display.has_focus():
            self.window.set_focus(None)
        self.display.set_read_only(True)

    def disconnected(self, *_: object) -> None:
        if not self.tunnel:
            return
        self.tunnel.stop()
        self.tunnel = None
        self.last_frame = 0.0
        self.retry()

    def retry(self, pending: bool = False, error: str = "") -> None:
        if self.ended:
            return
        self.start_error = error or self.start_error
        delay = self.state.retry(pending)
        GLib.timeout_add_seconds(delay, self.connect)
        self.sync()

    def key(self, _: Gtk.Window, event: Gdk.EventKey) -> bool:
        if self.online and isinstance(self.state.close, Unconfirmed) and event.keyval == Gdk.KEY_Escape:
            self.dismiss_error()
            return True
        return False

    def dismiss_error(self, *_: object) -> None:
        if isinstance(self.state.close, Unconfirmed):
            self.state.close = None
            self.sync()

    def sync(self) -> None:
        """Resolve the visible state once, including when two SSH replies cross."""
        state = self.state
        if self.ended:
            return
        if state.phase == "gone":
            if state.close == "sending":
                # Remove the window immediately. The bounded close request
                # determines whether the exit warrants a notification.
                self.window.hide()
            else:
                self.finish()
            return
        if self.online:
            if isinstance(state.close, Unconfirmed):
                self.pause_input()
                self.pause.present("Close unconfirmed", state.close.detail, busy=False)
                return
            self.pause.clear()
            self.display.set_read_only(False)
            self.display.grab_focus()
            if state.take_close():
                threading.Thread(target=self.send_close, daemon=True).start()
            return
        self.pause_input()
        if state.close == "queued":
            self.pause.present(
                "Waiting to close",
                f"Will ask {self.target.destination} to close the window.",
                busy=True,
            )
        elif state.phase == "opening":
            self.pause.present(f"Opening {self.name}", "", busy=True)
        elif state.phase == "frozen":
            self.pause.present("Connection lost", "Input paused until the picture returns.", busy=True)
        else:
            self.pause.present("Reconnecting", "", busy=True)

    def close_remote(self, *_: object) -> bool:
        self.state.request_close()
        self.sync()
        return True

    def send_close(self) -> None:
        try:
            result = client.close_window(self.target, self.session)
        except Exception as exc:
            result = Unconfirmed(str(exc) or "The server did not confirm the close.")
        GLib.idle_add(self.closed, result)

    def closed(self, result: CloseResult | Unconfirmed) -> None:
        if not self.ended:
            self.state.replied(result)
            self.sync()


def view(uri: str, session: str, name: str, desktop: str | None) -> None:
    with reports() as local:
        viewer = Viewer(Target.parse(uri), session, name, desktop, local)
        viewer.window.connect("destroy", lambda *_: Gtk.main_quit())
        Gtk.main()
