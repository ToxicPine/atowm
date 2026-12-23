"""Session-wide Codex availability. Account reads never start a thread or see a draft."""

import shlex
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from atowm.codex.client import Server, SignedOut, codex_executable, run
from atowm.environment import HOME, INHERITED
from atowm.reading import Absent, Checking, Failed, Ready, State
from atowm.ui.bindings import Gio, GLib


@dataclass(frozen=True)
class SignIn(Absent):
    message: str = "You’re signed out of Codex."
    home: str | None = None

    @property
    def command(self) -> str:
        prefix = f"CODEX_HOME={shlex.quote(self.home)} " if self.home else ""
        return f"{prefix}{codex_executable()} login"


class Access(State[bool]):
    def __init__(self, pool: ThreadPoolExecutor, *homes: str | None) -> None:
        super().__init__()
        self.pool = pool
        self.homes = tuple(dict.fromkeys(homes))
        self.running = self.dirty = self.stopped = False
        self.rejected: SignIn | None = None
        self.changed_at: dict[Path, float] = {}
        self.monitors: list[Gio.FileMonitor] = []
        for folder in {self.folder(home) for home in homes}:
            for name in ("auth.json", "config.toml"):
                try:
                    monitor = Gio.File.new_for_path(str(folder / name)).monitor_file(
                        Gio.FileMonitorFlags.NONE, None
                    )
                except GLib.Error:
                    continue  # The slow pass also covers keyrings and missed events.
                monitor.connect("changed", lambda *_, folder=folder: self.changed(folder))
                self.monitors.append(monitor)
        self.timer = GLib.timeout_add_seconds(60, self.reconcile)
        self.refresh()

    @staticmethod
    def folder(home: str | None) -> Path:
        return Path(home or INHERITED.get("CODEX_HOME") or HOME / ".codex")

    def check(self) -> SignIn | None:
        for home in self.homes:
            try:
                run(HOME, Server.require_access, home=home)
            except SignedOut:
                return SignIn(home=home)
        return None

    def signed_out(self, error: SignedOut, home: str | None) -> None:
        stale = error.started < self.changed_at.get(self.folder(home), 0)
        if error.rejected and stale:
            # The request used an older login. Check the replacement without
            # publishing a sign-out against it.
            self.refresh()
            return
        sign_in = SignIn(home=home)
        if error.rejected:
            # A rejected token can still be present locally. Don't retry a draft
            # on every reconciliation until credentials change or logout is observed.
            self.rejected = sign_in
        self.publish(sign_in)
        if stale or self.running:
            self.refresh()

    def changed(self, folder: Path) -> None:
        self.changed_at[folder] = time.monotonic()
        if self.rejected and self.folder(self.rejected.home) == folder:
            self.rejected = None
        self.refresh()

    def recheck(self) -> None:
        # A replacement login in a keyring need not produce a file event.
        self.publish(Checking())
        self.rejected = None
        for home in self.homes:
            self.changed_at[self.folder(home)] = time.monotonic()
        self.refresh()

    def reconcile(self) -> bool:
        if not self.running:
            self.refresh()
        return GLib.SOURCE_CONTINUE

    def refresh(self) -> None:
        if self.stopped:
            return
        if self.running:
            self.dirty = True
            return
        self.running = True
        self.pool.submit(self.check).add_done_callback(lambda f: GLib.idle_add(self.done, f))

    def done(self, result: Future[SignIn | None]) -> None:
        self.running = False
        if self.stopped:
            return
        if self.dirty:
            self.dirty = False
            self.refresh()
            return
        try:
            missing = result.result()
        except (OSError, ValueError) as error:
            self.publish(Failed("Could not check Codex sign-in.", str(error)))
        else:
            if missing and missing == self.rejected:
                self.rejected = None
            self.publish(missing or self.rejected or Ready(True))

    def stop(self) -> None:
        self.stopped = True
        GLib.source_remove(self.timer)
        for monitor in self.monitors:
            monitor.cancel()
        self.listeners.clear()
