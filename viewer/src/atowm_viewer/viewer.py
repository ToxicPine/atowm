"""One mapped GTK window, even across VNC and SSH failures."""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING

import gi

from atowm_viewer import Target, client
from atowm_viewer.client import CloseResult, DisplayPending, Lookup, Tunnel
from atowm_viewer.lifecycle import CloseError, Lifecycle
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
CHECK_AFTER = 2  # Let a closing display reconnect with its receipt first.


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
        self.checking = ""
        self.check_delay = CHECK_AFTER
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

        close_key = self.state.key
        start_error = self.start_error

        def worker() -> None:
            # A lost start reply can mean success. Probe the original ID,
            # never issue a second start, even if the first attempt timed out.
            error = start_error
            if desktop:
                try:
                    client.request(
                        self.target,
                        "start",
                        session=self.session,
                        key=self.session,
                        desktop=desktop,
                        path=self.target.path,
                    )
                except client.Rejected as exc:
                    # The remote explicitly declined. There is nothing to reattach.
                    GLib.idle_add(self.attached, None, str(exc))
                    return
                except Exception as exc:
                    error = str(exc) or "The server did not confirm the launch."
            lookup = None
            if close_key:
                lookup = Lookup("close", close_key)
            elif error:
                lookup = Lookup("start", self.session)
            try:
                tunnel = client.attach(self.target, self.session, self.local, lookup)
            except Exception as exc:
                GLib.idle_add(self.retry, isinstance(exc, DisplayPending), error)
                return
            GLib.idle_add(self.attached, tunnel, error, lookup)

        threading.Thread(target=worker, daemon=True).start()

    def attached(self, tunnel: Tunnel | None, error: str = "", lookup: Lookup | None = None) -> None:
        if self.ended:
            if tunnel:
                tunnel.stop()
            return
        if lookup and lookup.op == "start":
            if lookup.refusal:
                error = lookup.refusal
            elif lookup.reply and lookup.reply.get("status") == "ok":
                error = "The application ended before opening a window."
        elif lookup:
            self.state.reconcile(lookup)
        if tunnel is None:
            self.start_error = error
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
        if self.online and isinstance(self.state.close, CloseError) and event.keyval == Gdk.KEY_Escape:
            self.dismiss_error()
            return True
        return False

    def dismiss_error(self, *_: object) -> None:
        if isinstance(self.state.close, CloseError):
            self.state.close = None
            self.sync()

    def sync(self) -> None:
        """Resolve the visible state once, including when two SSH replies cross."""
        state = self.state
        if self.ended:
            return
        if state.close == "checking" and state.phase in ("live", "gone") and self.checking != state.key:
            self.checking = state.key
            GLib.timeout_add(self.check_delay * 1000, self.check_close, state.key)
            self.check_delay = min(15, self.check_delay * 2)
        if state.phase == "gone":
            if state.key:
                # Remove the window immediately. The bounded close request
                # determines whether the exit warrants a notification.
                self.window.hide()
            else:
                self.finish()
            return
        if self.online:
            if isinstance(state.close, CloseError):
                self.pause_input()
                if reason := state.close.refusal:
                    self.pause.present("Could not close window", reason, busy=False)
                else:
                    self.pause.present(
                        "Close unconfirmed", "Check the window before closing again.", busy=False
                    )
                return
            self.pause.clear()
            self.display.set_read_only(False)
            self.display.grab_focus()
            if key := state.take_close():
                self.check_delay = CHECK_AFTER
                threading.Thread(target=self.send_close, args=(key, self.control), daemon=True).start()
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

    @property
    def control(self) -> str:
        return self.tunnel.control if self.tunnel and self.tunnel.control else "none"

    def send_close(self, key: str, control: str) -> None:
        try:
            result = client.close_window(self.target, self.session, key, control)
        except client.Rejected as exc:
            result = CloseError(str(exc))
        except (ValueError, OSError):
            result = None  # Delivery is uncertain. Only look up the original request.
        GLib.idle_add(self.closed, key, result)

    def check_close(self, key: str) -> None:
        if self.ended or key != self.state.key:
            return
        if self.state.phase not in ("live", "gone"):
            self.checking = ""  # The next attach will carry the lookup.
            return
        control = self.control

        def worker() -> None:
            lookup = Lookup("close", key)
            try:
                lookup.check(self.target, self.session, control)
            except client.Rejected:
                # Older hosts don't implement the read-only receipt operation.
                pass
            except (ValueError, OSError):
                GLib.idle_add(self.checked, key, None)
                return
            GLib.idle_add(self.checked, key, lookup)

        threading.Thread(target=worker, daemon=True).start()

    def checked(self, key: str, lookup: Lookup | None) -> None:
        if self.ended or key != self.state.key:
            return
        self.checking = ""
        if lookup:
            self.state.reconcile(lookup)
        elif self.state.phase == "gone":
            self.state.replied(CloseError())
        self.sync()

    def closed(self, key: str, result: CloseResult | CloseError | None) -> None:
        if self.ended or key != self.state.key:
            return
        self.state.replied(result)
        self.sync()


def view(uri: str, session: str, name: str, desktop: str | None) -> None:
    with reports() as local:
        viewer = Viewer(Target.parse(uri), session, name, desktop, local)
        viewer.window.connect("destroy", lambda *_: Gtk.main_quit())
        Gtk.main()
