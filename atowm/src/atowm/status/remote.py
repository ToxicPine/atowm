"""Check SSH itself, even when the host has no shell tools or desktop support."""

from __future__ import annotations

import getpass
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path

from atowm_viewer import Target, zmx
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
        self.process: subprocess.Popen[bytes] | None = None
        self.control = "none"
        self.expires = 0.0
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

    def stop(self) -> None:
        self.stopped.set()
        if process := self.process:
            process.terminate()

    def watch(self, name: str, control: Path) -> bool:
        # OpenSSH publishes the control socket only after login. -N runs no
        # remote command. Protocol keepalives catch a stalled TCP connection.
        args = self.target.ssh_args(control=str(control))
        args[1:1] = ["-M", "-N", "-oControlPersist=no", "-oForkAfterAuthentication=no"]
        with subprocess.Popen(
            args,
            env=ssh_environment(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ) as ssh:
            self.process = ssh
            try:
                deadline = time.monotonic() + 10
                while not self.stopped.is_set() and ssh.poll() is None:
                    if control.is_socket():
                        self.control = str(control)
                        GLib.idle_add(self.update, name, True)
                        # Kitty can close while its own connection is down
                        # even if this independent master never went away.
                        while ssh.poll() is None and not self.stopped.is_set():
                            zmx.flush(self.target, self.control)
                            self.stopped.wait(1)
                        return True
                    if time.monotonic() >= deadline:
                        break
                    self.stopped.wait(0.1)
                return False
            finally:
                ssh.kill()
                self.process = None
                self.control = "none"

    def run(self) -> None:
        name = login(self.target)
        GLib.idle_add(self.update, name, False)
        delay = 1
        while not self.stopped.is_set():
            try:
                with tempfile.TemporaryDirectory(prefix="atowm-ssh-") as directory:
                    if self.watch(name, Path(directory) / "master"):
                        delay = 1
            except OSError:
                pass
            GLib.idle_add(self.update, name, False)
            self.stopped.wait(delay)
            delay = min(15, delay * 2)


class Server(Gtk.Box):
    def __init__(self) -> None:
        super().__init__(spacing=4)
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
