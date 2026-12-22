"""Session-wide Codex availability. Account reads never start a thread or see a draft."""

from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from atowm.codex.client import Server, SignedOut, run
from atowm.environment import HOME, INHERITED
from atowm.reading import Absent, Failed, Ready, State
from atowm.ui.bindings import Gio, GLib


@dataclass(frozen=True)
class SignIn(Absent):
    message: str = "Sign in to Codex to use Take Action."
    home: str | None = None


class Access(State[bool]):
    def __init__(self, pool: ThreadPoolExecutor, *homes: str | None) -> None:
        super().__init__()
        self.pool = pool
        self.homes = tuple(dict.fromkeys(homes))
        self.running = self.dirty = self.stopped = False
        self.rejected = False
        self.monitors: list[Gio.FileMonitor] = []
        default = Path(INHERITED.get("CODEX_HOME") or HOME / ".codex")
        for folder in {Path(home) if home else default for home in homes}:
            for name in ("auth.json", "config.toml"):
                try:
                    monitor = Gio.File.new_for_path(str(folder / name)).monitor_file(
                        Gio.FileMonitorFlags.NONE, None
                    )
                except GLib.Error:
                    continue  # The slow pass also covers keyrings and missed events.
                monitor.connect("changed", lambda *_: self.changed())
                self.monitors.append(monitor)
        self.timer = GLib.timeout_add_seconds(60, self.reconcile)
        self.refresh()

    def check(self) -> SignIn | None:
        for home in self.homes:
            try:
                run(HOME, Server.require_access, home=home)
            except SignedOut:
                return SignIn(home=home)
        return None

    def signed_out(self, error: SignedOut, home: str | None) -> None:
        # A rejected token can still be present locally. Don't retry a draft
        # on every reconciliation until credentials change or logout is observed.
        if self.running:
            self.dirty = True
        self.rejected = error.rejected
        self.publish(SignIn(home=home))

    def changed(self) -> None:
        self.rejected = False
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
            if missing:
                self.rejected = False
                self.publish(missing)
            elif not self.rejected:
                self.publish(Ready(True))

    def stop(self) -> None:
        self.stopped = True
        GLib.source_remove(self.timer)
        for monitor in self.monitors:
            monitor.cancel()
        self.listeners.clear()
