"""Real headless Sway, Kitty, wayvnc and GtkVnc. Substitute only SSH and the user manager."""

import json
import os
import signal
import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from unittest.mock import Mock, patch

from atowm.notifications.bus import NotificationBus
from atowm.notifications.feed import Notice
from atowm_common.gtk import BODY_LINE, NOTICE
from atowm_remote import server
from atowm_viewer import Target
from atowm_viewer.client import Rejected, Scan, attach, discover, fetch_icons, request, sessions
from atowm_viewer.status import MIN_MESSAGE_WIDTH
from atowm_viewer.viewer import Viewer
from gi.repository import Gtk, Pango


def pump(until: Callable[[], object]) -> None:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        if until():
            return
        time.sleep(0.01)
    raise RuntimeError(viewer.pause.heading.get_text() + " " + viewer.pause.detail.get_text())


target = Target.parse("ssh://example")
session = "a" * 32
directory = Path(os.environ["XDG_RUNTIME_DIR"]) / f"atowm-vnc-{session}"
directory.mkdir(mode=0o700)
env = dict(os.environ, RUNTIME_DIRECTORY=str(directory), ATOWM_DESKTOP="kitty.desktop", ATOWM_PROJECT="")
for variable in ("WAYLAND_DISPLAY", "SWAYSOCK", "DISPLAY"):
    env.pop(variable, None)
config = Path(server.__file__).with_name("remote.conf")
host = subprocess.Popen(["sway", "-c", str(config)], env=env)
closes: list[str] = []
notices: list[Notice] = []


def push(notice: Notice, _: int) -> int:
    notices.append(notice)
    return len(notices)


def guest_matches() -> bool:
    result = subprocess.check_output(
        ["swaymsg", "-s", str(directory / "ipc"), "-r", "-t", "get_outputs"]
    )
    rect = json.loads(result)[0]["rect"]
    display = viewer.display
    return (rect["width"], rect["height"]) == (
        display.get_allocated_width(),
        display.get_allocated_height(),
    )


def send(target: Target, op: str, *, scan: Scan | None = None, **fields: str) -> object:
    if op == "close":
        closes.append(fields["key"])
    return request(target, op, scan=scan, **fields)


def check_close_notifications() -> None:
    # Control the order of the two SSH replies without sleeping or waiting
    # for network timeouts. The close worker posts its result to GTK.
    with (
        patch.object(Viewer, "connect", return_value=None),
        patch("atowm_viewer.viewer.notify") as notify,
        patch("atowm_viewer.client.request") as close,
    ):
        active = Viewer(target, session, "Editor", None)
        active.state.live()
        active.tunnel = Mock()
        with patch.object(Gtk.Window, "is_active", return_value=True):
            active.disconnected()
            notify.assert_not_called()
            active.attached(None)
        notify.assert_called_once()
        notify.reset_mock()

        queued = Viewer(target, session, "Editor", None)
        queued.close_remote()
        queued.attached(None)
        assert queued.ended
        close.assert_not_called()
        notify.assert_not_called()

        # The window disappears immediately. Even if the first read-only
        # check fails, a later receipt can still explain the exit.
        accepted = {"status": "ok", "last_window": True}
        for replies, unexpected in (
            ([accepted], False),
            ([TimeoutError(), TimeoutError(), {"status": "ok", "receipt": accepted}], False),
            ([TimeoutError(), {"status": "ok", "receipt": {"status": "unknown"}}], True),
        ):
            notify.reset_mock()
            close.reset_mock()
            close.side_effect = replies
            closing = Viewer(target, session, "Editor", None)
            closing.state.live()
            closing.close_remote()
            closing.attached(None)
            assert not closing.window.get_visible()
            notify.assert_not_called()
            pump(lambda: closing.ended)
            assert [c.args[1] for c in close.call_args_list] == ["close"] + ["receipt"] * (
                len(replies) - 1
            )
            assert notify.call_count == int(unexpected)

        # A second outage cannot leave a hidden viewer alive indefinitely.
        with patch("atowm_viewer.viewer.FINAL_CHECK_MS", 100):
            notify.reset_mock()
            close.side_effect = TimeoutError()
            closing = Viewer(target, session, "Editor", None)
            closing.state.live()
            closing.close_remote()
            closing.attached(None)
            pump(lambda: closing.ended)
            notify.assert_called_once()


bus = NotificationBus(push, lambda _: False)
devices = subprocess.Popen(["test-devices"], stdout=subprocess.PIPE, text=True)
try:
    assert devices.stdout and devices.stdout.readline().strip() == "ready"
    with (
        patch.object(Target, "ssh", return_value=["atowm-remote"]),
        patch("atowm_viewer.client.request", send),
        patch("atowm_viewer.viewer.PROBE_AFTER", 0.5),
        patch("atowm_viewer.viewer.FREEZE_AFTER", 2),
        patch("atowm_viewer.viewer.RECONNECT_AFTER", 5),
    ):
        # The guest is already running in place of the user manager. Seed
        # its launch receipt, then let the packaged helper handle a duplicate
        # launch and hand the same connection to VNC without starting it again.
        launch = dict(op="start", session=session, key=session, desktop="kitty.desktop", path="")
        with patch.object(server, "start"):
            assert server.handle(launch) == {"status": "ok"}
        with patch.object(Target, "ssh", return_value=["atowm-remote"]) as ssh:
            viewer = Viewer(target, session, "Kitty", "kitty.desktop")
            assert viewer.pause.heading.get_text() == "Opening Kitty"
            assert viewer.pause.spinner.get_property("active") and not viewer.pause.detail.get_visible()
            card = viewer.pause.message
            minimum, natural = card.get_preferred_width()
            assert minimum < natural == MIN_MESSAGE_WIDTH < NOTICE.width
            viewer.pause.heading.set_text("Opening " + "W" * 100)
            assert card.get_preferred_width()[1] == NOTICE.width
            pump(lambda: viewer.online)
            ssh.assert_called_once()
        pump(guest_matches)
        assert viewer.display.get_allocated_height() == viewer.window.get_allocated_height()
        ipc = ["swaymsg", "-s", str(directory / "ipc")]
        subprocess.run([*ipc, "exec kitty --title other-window"], check=True)
        pump(lambda: viewer.window.get_title() == "other-window")

        # Click the original guest, through the now invisible overlay. Check
        # both the focused remote window and the local mirrored title.
        def click(x: int) -> None:
            subprocess.run(["swaymsg", f"seat seat0 cursor set {x} 300"], check=True)
            # Let GTK dispatch motion before the button event.
            moved = time.monotonic() + 0.2
            pump(lambda: time.monotonic() >= moved)
            subprocess.run(["swaymsg", "seat seat0 cursor press button1"], check=True)
            subprocess.run(["swaymsg", "seat seat0 cursor release button1"], check=True)

        pump(lambda: not viewer.pause.get_mapped())
        # An explicit refusal needs no receipt lookup. Back restores input.
        error = Rejected("Cannot close", "No focused window on " + "w" * 250)
        with patch("atowm_viewer.client.close_window", side_effect=error) as close:
            viewer.window.close()
            pump(lambda: viewer.pause.back.get_mapped() and viewer.pause.get_child_revealed())
            assert viewer.pause.heading.get_text() == "Could not close window"
            assert viewer.pause.back.has_focus() and viewer.display.get_read_only()
            assert not viewer.pause.spinner.get_visible()
            assert viewer.pause.back.get_allocated_height() >= 38
            assert card.get_allocated_width() == NOTICE.width
            detail = viewer.pause.detail.get_layout()
            assert detail.get_line_count() == 4 and detail.is_ellipsized()
            lines = detail.get_iter()
            baseline = lines.get_baseline()
            while lines.next_line():
                assert lines.get_baseline() - baseline == BODY_LINE * Pango.SCALE
                baseline = lines.get_baseline()
            viewer.pause.back.clicked()
            pump(lambda: not viewer.pause.get_mapped())
            assert viewer.display.has_focus() and not viewer.display.get_read_only()
            close.assert_called_once()
        # This close never reached the helper. Only a successful check with
        # no record of it may reveal the unconfirmed state.
        with patch("atowm_viewer.client.close_window", side_effect=TimeoutError):
            viewer.window.close()
            pump(lambda: viewer.state.pending and viewer.state.pending.phase != "sending")
            assert not viewer.pause.get_mapped()
            pump(lambda: viewer.pause.back.get_mapped() and viewer.pause.get_child_revealed())
            assert viewer.pause.heading.get_text() == "Close unconfirmed"
            assert card.get_allocated_width() == MIN_MESSAGE_WIDTH
            viewer.pause.back.clicked()
            pump(lambda: not viewer.pause.get_mapped())
        click(240)
        pump(lambda: viewer.window.get_title() != "other-window")
        click(1050)
        pump(lambda: viewer.window.get_title() == "other-window")

        # Drop the acknowledgement after Sway accepted the command. The VNC
        # stream survives. Only a read-only lookup may touch the new focus.
        def lose_reply(target: Target, op: str, *, scan: Scan | None = None, **fields: str) -> object:
            reply = send(target, op, scan=scan, **fields)
            if op == "close":
                raise TimeoutError
            return reply

        with patch("atowm_viewer.client.request", side_effect=lose_reply) as attempts:
            viewer.window.close()
            pump(lambda: viewer.window.get_title() != "other-window" and viewer.state.close is None)
            assert [call.args[1] for call in attempts.call_args_list] == ["close", "receipt"]
            assert attempts.call_args_list[0].kwargs["key"] == attempts.call_args_list[1].kwargs["key"]
            assert not viewer.pause.get_mapped()
        assert len(closes) == 1 and viewer.online
        # Simulate another viewer resizing the same guest. A remote configure
        # must not trigger a feedback loop that overrides the other viewer.
        subprocess.run(
            ["swaymsg", "-s", str(directory / "ipc"), "output HEADLESS-1 mode 960x680"], check=True
        )
        pump(lambda: viewer.display.get_width() == 960)
        settled = time.monotonic() + 0.6
        pump(lambda: time.monotonic() >= settled)
        assert viewer.display.get_width() == 960
        subprocess.run(["swaymsg", "output HEADLESS-1 mode 1152x792"], check=True)
        pump(lambda: viewer.display.get_allocated_width() < 1200 and guest_matches())
        assert [w.session for w in sessions(target)] == [session]
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, XDG_DATA_HOME=folder):
            entries = Path(folder) / "applications"
            entries.mkdir()
            (entries / "settings.desktop").write_text(
                "[Desktop Entry]\nType=Application\nName=Settings\nExec=true\nIcon=preferences-system-symbolic\n"
            )
            menu = discover(target)
            assert menu.revision and discover(target, previous=menu) is menu
            apps = {app.desktop: app for app in menu.apps}
            kitty, settings = apps["kitty.desktop"], apps["settings.desktop"]
            artwork = fetch_icons(target, (kitty, settings))
            pixels = artwork[kitty.icon].pixels
            assert pixels[0::4] != pixels[1::4] and 0 in pixels[3::4] and 255 in pixels[3::4]
            # A dark symbolic SVG must still be readable on the launcher's dark rows.
            symbol = artwork[settings.icon].pixels
            assert any(symbol[i] > 200 and symbol[i + 3] == 255 for i in range(0, len(symbol), 4))
            (entries / "settings.desktop").unlink()
            changed = discover(target, previous=menu)
            assert changed.revision != menu.revision
            assert settings.desktop not in {app.desktop for app in changed.apps}
        assert viewer.tunnel
        # A real stall has no EOF. Stop only the transport, leaving both
        # desktops and the connection alive, then recover on the same socket.
        tunnel = viewer.tunnel
        tunnel.process.send_signal(signal.SIGSTOP)
        try:
            pump(lambda: viewer.pause.get_child_revealed())
            assert not viewer.online and viewer.display.get_read_only()
            assert viewer.pause.heading.get_text() == "Connection lost"
            assert viewer.pause.detail.get_visible()
            heading, detail = viewer.pause.heading, viewer.pause.detail
            assert heading.get_style_context().get_color(heading.get_state_flags()) == (
                detail.get_style_context().get_color(detail.get_state_flags())
            )
        finally:
            tunnel.process.send_signal(signal.SIGCONT)
        pump(lambda: viewer.online and not viewer.pause.get_child_revealed())
        assert viewer.tunnel is tunnel and not viewer.display.get_read_only()
        # A prolonged stall must eventually replace even a half-open tunnel.
        tunnel.process.send_signal(signal.SIGSTOP)
        pump(lambda: not viewer.online)
        subprocess.run(["swaymsg", "output HEADLESS-1 mode 1440x900"], check=True)
        pump(lambda: viewer.pause.heading.get_text() == "Reconnecting")
        assert viewer.pause.spinner.get_property("active")
        assert not viewer.pause.detail.get_visible() and not viewer.pause.actions.get_visible()
        pump(lambda: viewer.online)
        assert viewer.tunnel is not tunnel and tunnel.process.poll() is not None
        pump(lambda: viewer.display.get_allocated_width() > 1200 and guest_matches())
        assert viewer.tunnel
        viewer.tunnel.process.send_signal(signal.SIGSTOP)
        pump(lambda: not viewer.online)
        viewer.window.close()
        pump(lambda: viewer.state.close == "queued")
        assert viewer.pause.heading.get_text() == "Waiting to close"
        assert viewer.pause.detail.get_visible()
        assert not viewer.pause.actions.get_visible()
        with subprocess.Popen(["wtype", "-s", "100", "-k", "Escape", "-s", "120"]) as keyboard:
            pump(lambda: keyboard.poll() is not None)
            assert keyboard.wait() == 0
        assert viewer.state.close == "queued"
        viewer.close_remote()
        assert len(closes) == 1
        # Even a second outage after delivery must not turn the requested
        # close into a loss notification or replay it on the next attach.
        with (
            patch("atowm_viewer.client.attach", side_effect=OSError("Offline")),
            patch("atowm_viewer.client.request", side_effect=lose_reply) as attempts,
        ):
            # Withhold the acknowledgement and interrupt the picture too.
            # The next attach must recover it after the display directory is gone.
            viewer.tunnel.process.send_signal(signal.SIGCONT)
            pump(lambda: viewer.state.pending and viewer.state.pending.phase != "sending")
            if viewer.tunnel:
                viewer.tunnel.process.terminate()
            pump(lambda: host.poll() is not None)
            directory.rename(directory.with_name("ended"))
            pump(
                lambda: (
                    viewer.state.delay >= 4
                    and viewer.state.pending
                    and viewer.state.pending.phase != "sending"
                )
            )
            assert [call.args[1] for call in attempts.call_args_list] == ["close"]
        pump(lambda: viewer.ended)
        assert len(closes) == len(set(closes)) == 2
        assert not notices
        # The same authoritative "gone" reply without a local close request
        # should retire the stale viewer and leave a single desktop notice.
        stale = Viewer(target, session, "Kitty & Tools", None)
        pump(lambda: not stale.window.get_realized() and notices)
        assert len(notices) == 1 and notices[0].title == "Remote window closed"
        assert "Kitty & Tools" in notices[0].body and "example" in notices[0].body
        # A lost launch reply only permits an attachment to the original
        # display. Recover its receipt even after the runtime directory is gone.
        with (
            patch.object(Target, "ssh", side_effect=[OSError("Offline"), ["atowm-remote"]]),
            patch("atowm_viewer.client.attach", wraps=attach) as connects,
        ):
            interrupted = Viewer(target, session, "Kitty", "kitty.desktop")
            pump(lambda: interrupted.pause.heading.get_text() == "Reconnecting")
            assert not interrupted.pause.detail.get_visible()
            pump(lambda: interrupted.ended and len(notices) == 2)
            assert [c.kwargs["desktop"] for c in connects.call_args_list] == ["kitty.desktop", None]
            assert connects.call_args.args[3].key == session
            assert notices[-1].title == "Could not open Kitty on example"
            assert notices[-1].body == "The application ended before opening a window."

        # An older helper returns just the launch acknowledgement. Continue
        # with a plain attach and report the same early exit either way.
        legacy = ["sh", "-c", """read -r request; echo '{"status":"ok"}'"""]
        with (
            patch.object(Target, "ssh", side_effect=[legacy, ["atowm-remote"]]),
            patch("atowm_viewer.client.attach", wraps=attach) as connects,
        ):
            failed = Viewer(target, session, "Editor", "editor.desktop")
            pump(lambda: failed.state.delay == 2)
            assert failed.pause.heading.get_text() == "Opening Editor"
            pump(lambda: failed.ended and len(notices) == 3)
            assert notices[-1].body == "The application ended before opening a window."
            assert connects.call_args.kwargs["desktop"] is None
        # The path can vanish between discovery and launch. A refusal is
        # definitive and needs no second SSH connection.
        with patch("atowm_viewer.client.attach", wraps=attach) as connects:
            missing = Target.parse("ssh://example/missing-project")
            assert "kitty.desktop" in {app.desktop for app in discover(missing).apps}
            failed = Viewer(missing, "b" * 32, "Editor", "kitty.desktop")
            pump(lambda: failed.ended and len(notices) == 4)
            assert notices[-1].title == "Could not open Editor on example"
            assert notices[-1].body == "Directory not found · /missing-project"
            connects.assert_called_once()
        check_close_notifications()
        print("Guest resize, stall recovery, reattach, intentional close and window loss passed")
finally:
    devices.terminate()
    devices.wait()
    bus.stop()
    if host.poll() is None:
        host.terminate()
    host.wait()
