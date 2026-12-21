"""Share one small SSH echo stream across visible workspaces on the same host."""

from __future__ import annotations

import getpass
import os
import selectors
import subprocess
import threading
import time
from collections.abc import Callable

from atowm_viewer import Target
from atowm_viewer.client import ssh_environment

from atowm.ui import glyphs
from atowm.ui.bindings import GLib, Gtk, Pango
from atowm.ui.widgets import label, set_class


def login(target: Target) -> str:
    if "@" in target.destination:
        return target.destination
    # Resolve User directives even when the server is down. Keep the host alias.
    try:
        config = subprocess.run(
            ["ssh", "-G", *target.ssh_args()[1:]],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            env=ssh_environment(),
            timeout=3,
        )
        for line in config.stdout.decode(errors="replace").splitlines():
            if line.startswith("user "):
                return f"{line[5:]}@{target.destination}"
    except (OSError, subprocess.TimeoutExpired):
        pass
    return f"{getpass.getuser()}@{target.destination}"


class Connection:
    def __init__(self, target: Target, changed: Callable[[], None]) -> None:
        self.target = target
        self.name = target.destination
        self.changed = changed
        self.stopped = threading.Event()
        self.lost: float | None = time.monotonic()
        threading.Thread(target=self.run, daemon=True).start()

    def state(self) -> str:
        if self.lost is None:
            return "connected"
        return "retrying" if time.monotonic() - self.lost < 15 else "unreachable"

    def update(self, name: str, online: bool) -> None:
        if self.stopped.is_set():
            return
        self.name = name
        if online:
            self.lost = None
        elif self.lost is None:
            self.lost = time.monotonic()
        self.changed()

    def ping(self, ssh: subprocess.Popen[bytes], timeout: int) -> bool:
        assert ssh.stdin and ssh.stdout
        ssh.stdin.write(b".")
        ssh.stdin.flush()
        deadline = time.monotonic() + timeout
        with selectors.DefaultSelector() as poll:
            poll.register(ssh.stdout, selectors.EVENT_READ)
            while not self.stopped.is_set() and time.monotonic() < deadline:
                if poll.select(1):
                    return os.read(ssh.stdout.fileno(), 1) == b"."
        return False

    def run(self) -> None:
        name = login(self.target)
        delay = 0
        GLib.idle_add(self.update, name, False)
        while not self.stopped.is_set():
            connected = False
            try:
                # Avoid a fresh login every few seconds. A silent TCP connection
                # isn't proof of life, so require a round trip on the SSH channel.
                with subprocess.Popen(
                    [*self.target.ssh_args(), "cat"],
                    env=ssh_environment(),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                ) as ssh:
                    try:
                        while not self.stopped.is_set() and self.ping(ssh, 5 if connected else 9):
                            if not connected:
                                connected = True
                                GLib.idle_add(self.update, name, True)
                                delay = 0
                            if self.stopped.wait(3):
                                return
                    finally:
                        ssh.kill()
            except OSError:
                pass
            GLib.idle_add(self.update, name, False)
            delay = min(15, max(1, delay * 2))
            self.stopped.wait(delay)


class Server(Gtk.Box):
    def __init__(self) -> None:
        super().__init__(spacing=6)
        self.previous: tuple[str, int | None, str] | None = None
        self.add(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        self.icon = glyphs.Icon(glyphs.SERVER)
        self.add(self.icon)
        self.name = label("", "linkName", 28)
        self.name.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self.add(self.name)
        self.show_all()
        self.set_no_show_all(True)
        self.hide()

    def display(self, connection: Connection | None) -> None:
        if connection is None:
            self.previous = None
            self.hide()
            return
        state = connection.state()
        current = connection.name, connection.target.port, state
        if self.previous == current:
            return
        self.previous = current
        labels = {"connected": "Connected", "retrying": "Connecting", "unreachable": "Unreachable"}
        for key in labels:
            set_class(self.icon, "ssh-" + key, state == key)
        self.name.set_text(connection.name)
        port = connection.target.port
        endpoint = connection.name + (f":{port}" if port else "")
        tip = f"SSH · {endpoint} · {labels[state]}"
        self.name.set_tooltip_text(tip)
        self.icon.set_tooltip_text(tip)
        self.name.get_accessible().set_name(tip)
        self.show()
