"""Supervise one application display inside its private Sway session."""

from __future__ import annotations

import json
import os
import select
import socket
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from atowm_common import macos, sway
from atowm_common.cli import Parser, fail
from atowm_common.desktop import command

from atowm_remote.server import application

STARTUP_TIMEOUT = 45
LAST_WINDOW_GRACE = 1.5


def caption(windows: list[sway.Node], fallback: str) -> str:
    name = next((w.get("name") for w in windows if w.get("focused")), None)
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
    """Run inside the new Sway. Track its actual windows, including forked apps."""
    Parser(description="Supervise a private atowm display inside Sway.").parse_args()
    if not all(
        k in os.environ for k in ("RUNTIME_DIRECTORY", "ATOWM_DESKTOP", "ATOWM_PROJECT", "SWAYSOCK")
    ):
        fail("Run inside an atowm remote display")
    directory = Path(os.environ["RUNTIME_DIRECTORY"])
    desktop = os.environ["ATOWM_DESKTOP"]
    app = application(desktop)
    sway.use(os.environ["SWAYSOCK"])
    (directory / "ipc").symlink_to(os.environ["SWAYSOCK"])
    info = dict(desktop=desktop, name=app.get_display_name(), path=os.environ["ATOWM_PROJECT"])
    pending = directory / "pending"
    pending.write_text(json.dumps(info))
    pending.rename(directory / "app.json")
    events = subprocess.Popen(
        ["swaymsg", "-m", "-r", "-t", "subscribe", '["window"]'], stdout=subprocess.PIPE
    )
    assert events.stdout
    child = None
    if not isinstance(app, macos.Application) and not app.get_commandline():
        app.launch([], None)  # Over D-Bus.
    else:
        child = subprocess.Popen(command(app), cwd=app.get_string("Path") or None)

    # Allow slow starts and short gaps between a splash screen and the main
    # window. Re-check the tree on events instead of relying on a launcher PID.
    expires: float | None = time.monotonic() + STARTUP_TIMEOUT
    server = WayVNC(directory, info["name"])
    title = info["name"]
    next_query = 0.0
    while True:
        if expires is None:
            server.sync(title)
        elif server.process is None and child and child.poll():
            return
        if select.select([events.stdout], [], [], 1)[0]:
            # Coalesce animated titles before forking to read the current tree.
            if (delay := next_query - time.monotonic()) > 0:
                time.sleep(delay)
            if not os.read(events.stdout.fileno(), 65536):
                return
        elif expires is None:
            continue
        next_query = time.monotonic() + 0.15
        windows = sway.windows(sway.query("get_tree"))
        if windows:
            title = caption(windows, info["name"])
            expires = None
        elif expires is None:
            expires = time.monotonic() + LAST_WINDOW_GRACE
        elif time.monotonic() >= expires:
            return
