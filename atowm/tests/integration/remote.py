"""Real headless Sway, Kitty, wayvnc and GtkVnc. Substitute only SSH and the user manager."""

import json
import os
import signal
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

from atowm.notifications.bus import NotificationBus
from atowm.notifications.feed import Notice
from atowm_remote import server
from atowm_viewer import Target
from atowm_viewer.client import discover, request
from atowm_viewer.viewer import Viewer
from gi.repository import Gtk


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
operations = []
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


def send(target: Target, op: str, **fields: str) -> object:
    operations.append(op)
    if op == "start":
        # Simulate an accepted launch whose reply never reached the client.
        raise TimeoutError
    return request(target, op, **fields)


bus = NotificationBus(push, lambda _: False)
try:
    with (
        patch.object(Target, "ssh", return_value=["atowm-remote"]),
        patch("atowm_viewer.viewer.request", send),
        patch("atowm_viewer.viewer.PROBE_AFTER", 0.5),
        patch("atowm_viewer.viewer.FREEZE_AFTER", 2),
        patch("atowm_viewer.viewer.RECONNECT_AFTER", 5),
    ):
        viewer = Viewer(target, session, "Kitty", "kitty.desktop")
        pump(lambda: viewer.online)
        pump(guest_matches)
        assert viewer.display.get_allocated_height() == viewer.window.get_allocated_height()
        ipc = ["swaymsg", "-s", str(directory / "ipc")]
        subprocess.run([*ipc, "exec kitty --title other-window"], check=True)
        pump(lambda: viewer.window.get_title() == "other-window")
        subprocess.run([*ipc, "kill"], check=True)
        pump(lambda: viewer.window.get_title() != "other-window")
        viewer.confirm()
        assert viewer.display.get_read_only() and viewer.pause.get_reveal_child()
        viewer.keep.clicked()
        assert not viewer.display.get_read_only() and not viewer.pause.get_reveal_child()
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
        assert [app.session for app in discover(target) if app.session] == [session]
        assert viewer.tunnel
        # A real stall has no EOF. Stop only the transport, leaving both
        # desktops and the connection alive, then recover on the same socket.
        tunnel = viewer.tunnel
        tunnel.process.send_signal(signal.SIGSTOP)
        try:
            pump(lambda: viewer.pause.get_child_revealed())
            assert not viewer.online and viewer.display.get_read_only()
            assert viewer.pause.heading.get_text() == "Picture frozen"
            viewer.close_remote()
            assert operations == ["start"]
        finally:
            tunnel.process.send_signal(signal.SIGCONT)
        pump(lambda: viewer.online and not viewer.pause.get_child_revealed())
        assert viewer.tunnel is tunnel and not viewer.display.get_read_only()
        # A prolonged stall must eventually replace even a half-open tunnel.
        tunnel.process.send_signal(signal.SIGSTOP)
        pump(lambda: not viewer.online)
        subprocess.run(["swaymsg", "output HEADLESS-1 mode 1440x900"], check=True)
        viewer.confirm()
        assert viewer.quit_app.get_parent() is None and operations == ["start"]
        pump(lambda: viewer.online)
        assert viewer.tunnel is not tunnel and tunnel.process.poll() is not None
        pump(lambda: viewer.display.get_allocated_width() > 1200 and guest_matches())
        viewer.confirm()
        assert viewer.quit_app.get_parent() is viewer.pause.buttons
        viewer.quit_app.clicked()
        pump(lambda: host.poll() is not None)
        # Simulate systemd's RuntimeDirectory cleanup before the next attach.
        directory.rename(directory.with_name("ended"))
        pump(lambda: not viewer.window.get_realized())
        assert operations == ["start", "close"]
        assert not notices
        # The same authoritative "gone" reply without a local close request
        # should retire the stale viewer and leave a single desktop notice.
        stale = Viewer(target, session, "Kitty & Tools", None)
        pump(lambda: not stale.window.get_realized() and notices)
        assert len(notices) == 1 and notices[0].title == "Remote window closed"
        assert "Kitty & Tools" in notices[0].body and "example" in notices[0].body
        print("Guest resize, stall recovery, reattach, intentional close and window loss passed")
finally:
    bus.stop()
    if host.poll() is None:
        host.terminate()
    host.wait()
