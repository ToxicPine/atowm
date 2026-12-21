"""Check SSH itself, even when the host has no shell tools or desktop support."""

from __future__ import annotations

import getpass
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import BinaryIO

from atowm_viewer import Target, ssh_environment, zmx
from atowm_viewer.client import RequestError

from atowm.session.applications import Applications
from atowm.ui.bindings import Gdk, GLib


def login(target: Target) -> str:
    # Resolve User directives even when the server is down. Keep the host alias.
    try:
        config = subprocess.run(
            target.ssh_args("-G"),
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
    def __init__(self, target: Target, pool: ThreadPoolExecutor, changed: Callable[[], None]) -> None:
        self.target = target
        self.projects: set[Target] = set()
        self.control: str | None = None
        self.error: RequestError | None = None
        self.apps = Applications(self, pool)
        self.name = target.destination
        self.changed = changed
        self.stopped = threading.Event()
        self.process: subprocess.Popen[bytes] | None = None
        self.lost: float | None = time.monotonic()
        threading.Thread(target=self.run, daemon=True).start()

    def state(self) -> str:
        if self.lost is None:
            return "connected"
        return "retrying" if time.monotonic() - self.lost < 15 else "unreachable"

    def rename(self, name: str) -> None:
        if self.name != name and not self.stopped.is_set():
            self.name = name
            self.changed()

    def show(self, projects: set[Target]) -> None:
        if self.projects != projects:
            self.projects = projects
            self.apps.restart()

    def update(self, control: str | None = None, detail: str = "") -> None:
        if self.stopped.is_set():
            return
        self.control = control
        self.error = None if control else RequestError("SSH connection failed", detail)
        self.apps.restart()
        if control:
            self.lost = None
        elif self.lost is None:
            self.lost = time.monotonic()
        self.changed()

    def stop(self) -> None:
        self.stopped.set()
        self.apps.stop()
        if process := self.process:
            process.terminate()

    def watch(self, control: Path, diagnostic: BinaryIO) -> bool:
        # OpenSSH publishes the control socket only after login. -N runs no
        # remote command. Protocol keepalives catch a stalled TCP connection.
        args = self.target.ssh_args(
            "-M", "-N", "-oControlPersist=no", "-oForkAfterAuthentication=no", control=str(control)
        )
        with subprocess.Popen(
            args,
            env=ssh_environment(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=diagnostic,
        ) as ssh:
            self.process = ssh
            try:
                deadline = time.monotonic() + 10
                while not self.stopped.is_set() and ssh.poll() is None:
                    if control.is_socket():
                        GLib.idle_add(self.update, str(control))
                        # Kitty can close while its own connection is down
                        # even if this independent master never went away.
                        while ssh.poll() is None and not self.stopped.is_set():
                            zmx.flush(self.target, str(control))
                            self.stopped.wait(1)
                        return True
                    if time.monotonic() >= deadline:
                        break
                    self.stopped.wait(0.1)
                return False
            finally:
                ssh.kill()
                self.process = None

    def run(self) -> None:
        delay = 1
        while not self.stopped.is_set():
            try:
                with (
                    tempfile.TemporaryDirectory(prefix="atowm-ssh-") as directory,
                    tempfile.TemporaryFile() as log,
                ):
                    if self.watch(Path(directory) / "master", log):
                        delay = 1
                    log.seek(0)
                    detail = log.read(512).decode(errors="replace").strip()
            except OSError as error:
                detail = str(error)
            GLib.idle_add(self.update, None, detail)
            self.stopped.wait(delay)
            delay = min(15, delay * 2)


class Connections:
    """Share one SSH login per endpoint across visible workspaces and short visits away."""

    def __init__(self, pool: ThreadPoolExecutor, changed: Callable[[], None]) -> None:
        self.pool = pool
        self.changed = changed
        self.names: dict[Target, str] = {}
        self.pending: dict[Target, list[Callable[[str], None]]] = {}
        self.links: dict[Target, Connection] = {}
        self.idle: dict[Target, int] = {}

    def name(self, target: Target) -> str:
        return self.names.get(target.endpoint, target.destination)

    def resolve(self, target: Target, display: Callable[[str], None]) -> None:
        """Share one local ssh -G lookup between the bar and all rows for an alias."""
        endpoint = target.endpoint
        display(self.name(endpoint))
        if "@" in endpoint.destination or endpoint in self.names:
            return
        if endpoint in self.pending:
            self.pending[endpoint].append(display)
            return
        self.pending[endpoint] = [display]
        future = self.pool.submit(login, endpoint)
        future.add_done_callback(lambda f: GLib.idle_add(self.resolved, endpoint, f.result()))

    def resolved(self, endpoint: Target, name: str) -> None:
        self.names[endpoint] = name
        for display in self.pending.pop(endpoint, []):
            display(name)

    def sync(self, remotes: dict[Gdk.Monitor, Target]) -> dict[Gdk.Monitor, Connection]:
        endpoints = {monitor: target.endpoint for monitor, target in remotes.items()}
        active: dict[Target, set[Target]] = {}
        for monitor, endpoint in endpoints.items():
            active.setdefault(endpoint, set()).add(remotes[monitor])
        for target, projects in active.items():
            if timer := self.idle.pop(target, None):
                GLib.source_remove(timer)
            if target not in self.links:
                self.links[target] = Connection(target, self.pool, self.changed)
                self.resolve(target, self.links[target].rename)
            self.links[target].show(projects)
        for target in self.links.keys() - active - self.idle.keys():
            self.links[target].show(set())
            self.idle[target] = GLib.timeout_add_seconds(30, self.expire, target)
        return {monitor: self.links[target] for monitor, target in endpoints.items()}

    def applications(self, target: Target) -> Applications | None:
        link = self.links.get(target.endpoint)
        return link.apps if link else None

    def control_path(self, target: Target) -> str:
        link = self.links.get(target.endpoint)
        return link.control if link and link.control else "none"

    def expire(self, target: Target) -> None:
        del self.idle[target]
        self.links.pop(target).stop()

    def stop(self) -> None:
        for timer in self.idle.values():
            GLib.source_remove(timer)
        self.idle.clear()
        self.pending.clear()
        for link in self.links.values():
            link.stop()
        self.links.clear()
