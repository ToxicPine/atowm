"""Real headless Sway, Kitty, wayvnc and GtkVnc. Substitute only SSH and the user manager."""

import os
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

from atowm.remote import Target, server
from atowm.remote.client import discover, request
from atowm.remote.viewer import Viewer
from atowm.theme import load_theme
from atowm.ui.bindings import Gtk


def pump(until: Callable[[], object]) -> None:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        if until():
            return
        time.sleep(0.01)
    raise RuntimeError(viewer.status.get_text())


load_theme()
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


def send(target: Target, op: str, **fields: str) -> object:
    operations.append(op)
    if op == "start":
        # Simulate an accepted launch whose reply never reached the client.
        raise TimeoutError
    return request(target, op, **fields)


try:
    with (
        patch.object(Target, "ssh", return_value=["atowm", "remote"]),
        patch("atowm.remote.viewer.request", send),
    ):
        viewer = Viewer(target, session, "Kitty", "kitty.desktop")
        pump(lambda: viewer.online)
        assert [app.session for app in discover(target) if app.session] == [session]
        assert viewer.tunnel
        viewer.tunnel.process.kill()
        pump(lambda: not viewer.online)
        viewer.confirm()
        assert not viewer.actions.get_visible() and operations == ["start"]
        pump(lambda: viewer.online)
        viewer.confirm()
        assert viewer.actions.get_visible()
        viewer.quit_app.clicked()
        pump(lambda: host.poll() is not None)
        # Simulate systemd's RuntimeDirectory cleanup before the next attach.
        directory.rename(directory.with_name("ended"))
        pump(lambda: not viewer.window.get_realized())
        assert operations == ["start", "close"]
        print("Remote display survived transport loss, reattached, closed once and retired")
finally:
    if host.poll() is None:
        host.terminate()
    host.wait()
