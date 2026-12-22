"""Check SSH itself, even when the host has no shell tools or desktop support."""

from __future__ import annotations

import os
import pwd
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import BinaryIO

from atowm_viewer import Target, ssh_environment, zmx

from atowm.reading import Checking, Failed, Ready, State, Unavailable
from atowm.session.applications import Applications
from atowm.ui.bindings import Gdk, GLib

UNREACHABLE_MS = 15_000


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
    return f"{pwd.getpwuid(os.getuid()).pw_name}@{target.destination}"


class Connection(State[str]):
    """A ready connection publishes the path of its OpenSSH master socket."""

    def __init__(self, target: Target, login: State[str]) -> None:
        super().__init__()
        self.target = target
        self.login = login
        self.apps = Applications(self)
        self.stopped = threading.Event()
        self.process: subprocess.Popen[bytes] | None = None
        self.queue = zmx.pending(target)
        self.timer = GLib.timeout_add(UNREACHABLE_MS, self.unreachable)
        threading.Thread(target=self.run, daemon=True).start()

    @property
    def control(self) -> str | None:
        return None if isinstance(self.current, Unavailable) else self.current.value

    def unreachable(self) -> None:
        self.timer = 0
        self.publish(Failed("SSH unreachable"))

    def cancel_timeout(self) -> None:
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0

    def update(self, control: str | None = None, detail: str = "") -> None:
        if self.stopped.is_set():
            return
        if control:
            self.cancel_timeout()
            self.publish(Ready(control))
        elif self.control:
            # Subsequent failed attempts belong to the same outage.
            self.timer = GLib.timeout_add(UNREACHABLE_MS, self.unreachable)
            self.publish(Checking())
        self.apps.restart(None if control else Failed("SSH connection failed", detail))

    def stop(self) -> None:
        self.stopped.set()
        self.cancel_timeout()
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
                        retry_at = 0.0
                        while ssh.poll() is None and not self.stopped.is_set():
                            if time.monotonic() >= retry_at and not zmx.flush(
                                self.queue, self.target, str(control)
                            ):
                                retry_at = time.monotonic() + 15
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
        # Slow scans cannot exhaust the desktop pool, even after reopening
        # recovery several times. Threads start only on the first request.
        self.recovery = ThreadPoolExecutor(max_workers=4, thread_name_prefix="recovery")
        self.changed = changed
        self.names: dict[Target, State[str]] = {}
        self.links: dict[Target, Connection] = {}
        self.idle: dict[Target, int] = {}

    def name(self, target: Target) -> str:
        state = self.names.get(target.endpoint)
        if state and not isinstance(state.current, Unavailable):
            return state.current.value
        return target.destination

    def resolve(self, target: Target) -> State[str]:
        """Share one local ssh -G lookup between the bar and all rows for an alias."""
        endpoint = target.endpoint
        if endpoint not in self.names:
            state = self.names[endpoint] = State[str]()
            if "@" in endpoint.destination:
                state.publish(Ready(endpoint.destination))
            else:
                future = self.pool.submit(login, endpoint)
                future.add_done_callback(lambda f: GLib.idle_add(self.resolved, endpoint, f.result()))
        return self.names[endpoint]

    def resolved(self, endpoint: Target, name: str) -> None:
        if state := self.names.get(endpoint):
            state.publish(Ready(name))
            self.changed()

    def sync(self, remotes: dict[Gdk.Monitor, Target]) -> dict[Gdk.Monitor, Connection]:
        endpoints = {monitor: target.endpoint for monitor, target in remotes.items()}
        active = set(endpoints.values())
        for target in active:
            if timer := self.idle.pop(target, None):
                GLib.source_remove(timer)
            elif target not in self.links:
                self.links[target] = Connection(target, self.resolve(target))
        for target in self.links.keys() - active - self.idle.keys():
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
        self.names.clear()
        self.recovery.shutdown(wait=False, cancel_futures=True)
        for link in self.links.values():
            link.stop()
        self.links.clear()
