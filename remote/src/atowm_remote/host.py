"""Supervise one application display inside its private compositor."""

from __future__ import annotations

import json
import os
import select
import socket
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from atowm_common.cli import Parser, fail
from atowm_common.desktop import command

from atowm_remote.server import SOCKET, application
from atowm_remote.toplevels import Toplevels, Window

STARTUP_TIMEOUT = 45
LAST_WINDOW_GRACE = 1.5


def caption(windows: list[Window], fallback: str) -> str:
    name = next((window.title for window in windows if window.focused), None)
    # WayVNC's desktop-name control field holds 256 bytes including the NUL.
    title = " ".join((name or "").split()) or fallback
    return title.encode()[:255].decode(errors="ignore")


def rename(control: Path, title: str) -> bool:
    # Use WayVNC's local JSON control socket so frequent title changes don't
    # spawn a CLI process or put arbitrary window titles on a command line.
    change = dict(method="set-desktop-name", params={"desktop-name": title}, id=1)
    try:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(0.5)
            client.connect(str(control))
            client.sendall(json.dumps(change).encode())
            return json.loads(client.recv(1024))["code"] == 0
    except (OSError, ValueError, KeyError):
        return False  # Retry after startup or a server restart.


@dataclass
class WayVNC:
    """Keep the transport replaceable without restarting the guest application."""

    directory: Path
    name: str
    process: subprocess.Popen[bytes] | None = None
    restart_at: float = 0
    sent: str = ""

    def sync(self, title: str) -> None:
        control = self.directory / "control"
        if self.process is None or self.process.poll() is not None:
            if time.monotonic() < self.restart_at:
                return
            endpoint = self.directory / "vnc"
            endpoint.unlink(missing_ok=True)
            control.unlink(missing_ok=True)
            self.process = subprocess.Popen(
                ["wayvnc", "-n", self.name, "-C", "/dev/null", "-S", str(control), f"unix:{endpoint}"]
            )
            self.restart_at = time.monotonic() + 1
            self.sent = self.name
        if title != self.sent and rename(control, title):
            self.sent = title


def host() -> None:
    """Run inside the new compositor. Track its actual windows, including forked apps."""
    Parser(description="Supervise a private atowm display.").parse_args()
    if not all(k in os.environ for k in ("RUNTIME_DIRECTORY", "ATOWM_DESKTOP", "ATOWM_PROJECT")):
        fail("Run inside an atowm remote display")
    directory = Path(os.environ["RUNTIME_DIRECTORY"])
    desktop = os.environ["ATOWM_DESKTOP"]
    app = application(desktop)
    display = Toplevels(directory / SOCKET)
    os.environ["XDG_RUNTIME_DIR"] = str(directory.parent)
    os.environ["WAYLAND_DISPLAY"] = f"{directory.name}/{SOCKET}"
    info = dict(desktop=desktop, name=app.get_display_name(), path=os.environ["ATOWM_PROJECT"])
    pending = directory / "pending"
    pending.write_text(json.dumps(info))
    pending.rename(directory / "app.json")
    child = None
    if app.get_commandline():
        child = subprocess.Popen(command(app), cwd=app.get_string("Path") or None)
    else:
        app.launch([], None)

    # Allow slow starts and short gaps between a splash screen and the main
    # window. Re-check the windows on events instead of relying on a launcher PID.
    expires: float | None = time.monotonic() + STARTUP_TIMEOUT
    server = WayVNC(directory, info["name"])
    title = info["name"]
    next_read = 0.0
    while True:
        if expires is None:
            server.sync(title)
        elif server.process is None and child and child.poll():
            return
        if select.select([display], [], [], 1)[0]:
            # Coalesce animated titles.
            if (delay := next_read - time.monotonic()) > 0:
                time.sleep(delay)
            if not display.read():
                return
        elif expires is None:
            continue
        next_read = time.monotonic() + 0.15
        windows = display.windows
        if windows:
            title = caption(windows, info["name"])
            expires = None
        elif expires is None:
            expires = time.monotonic() + LAST_WINDOW_GRACE
        elif time.monotonic() >= expires:
            return
