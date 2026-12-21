"""Observe linked HEADs for the lifetime of their catalogue entries."""

from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from atowm.projects import linked_head
from atowm.reading import Absent, Failed, Reading, Ready, State, Unavailable
from atowm.ui.bindings import Gio, GLib


class Worktree(State[str]):
    def __init__(self, pool: ThreadPoolExecutor, cwd: str, changed: Callable[[], None]) -> None:
        super().__init__()
        self.pool, self.cwd, self.changed = pool, cwd, changed
        self.head: Path | None = None
        self.monitor: Gio.FileMonitor | None = None
        self.closed = self.dirty = self.running = False
        self.retry = 0
        self.failures = 0
        self.refresh()

    @property
    def branch(self) -> str:
        return "" if isinstance(self.current, Unavailable) else self.current.value

    def refresh(self) -> None:
        if self.closed:
            return
        if self.running:
            self.dirty = True
            return
        if self.retry:
            GLib.source_remove(self.retry)
            self.retry = 0
        self.running = True
        if self.head is None:
            self.pool.submit(linked_head, self.cwd).add_done_callback(
                lambda f: GLib.idle_add(self.discovered, f)
            )
        else:
            self.pool.submit(self.head.read_text, errors="replace").add_done_callback(
                lambda f: GLib.idle_add(self.received, f)
            )

    def discovered(self, result: Future[Path | None]) -> None:
        if self.closed:
            return
        self.running = False
        try:
            self.head = result.result()
            if self.head is None:
                self.publish(Absent("Not a linked worktree"))
                return
            # Watch before the first read so a checkout during discovery is observed.
            self.monitor = Gio.File.new_for_path(str(self.head)).monitor_file(
                Gio.FileMonitorFlags.NONE, None
            )
            self.monitor.connect("changed", lambda *_: self.refresh())
        except GLib.Error as error:
            # A full inotify watch table need not hide a readable branch.
            logging.warning("Cannot monitor worktree %s: %s", self.cwd, error)
        except (OSError, ValueError) as error:
            self.failed(error)
            return
        self.refresh()

    def received(self, result: Future[str]) -> None:
        if self.closed:
            return
        self.running = False
        dirty, self.dirty = self.dirty, False
        try:
            ref = result.result().strip()
        except OSError as error:
            if dirty:
                self.refresh()
            else:
                self.failed(error)
            return
        branch = ref.removeprefix("ref: refs/heads/") if ref.startswith("ref: ") else ref[:8]
        if not branch:
            self.failed(ValueError("Empty Git HEAD"))
            return
        self.failures = 0
        self.publish(Ready(branch))
        if dirty:
            self.refresh()
        elif not self.monitor:
            self.retry = GLib.timeout_add_seconds(60, self.retry_read)

    def failed(self, error: Exception) -> None:
        if not isinstance(self.current, Failed):
            logging.warning("Cannot read worktree %s: %s", self.cwd, error)
        self.publish(Failed(str(error)))
        if isinstance(error, FileNotFoundError) and self.monitor:
            # A deleted worktree may have lost the entire Git metadata directory.
            # Recheck the checkout itself on the next attempt.
            self.monitor.cancel()
            self.monitor = None
        self.failures = min(5, self.failures + 1)
        self.retry = GLib.timeout_add_seconds(10 * 2**self.failures, self.retry_read)

    def retry_read(self) -> None:
        self.retry = 0
        if not self.monitor:
            self.head = None
        self.refresh()

    def publish(self, reading: Reading[str]) -> None:
        previous = self.branch
        super().publish(reading)
        if previous != self.branch:
            self.changed()

    def stop(self) -> None:
        self.closed = True
        if self.retry:
            GLib.source_remove(self.retry)
        if self.monitor:
            self.monitor.cancel()
        self.listeners.clear()


class Worktrees:
    def __init__(self, pool: ThreadPoolExecutor, changed: Callable[[], None]) -> None:
        self.pool, self.changed = pool, changed
        self.entries: dict[str, Worktree] = {}

    def sync(self, directories: set[str]) -> None:
        for cwd in self.entries.keys() - directories:
            self.entries.pop(cwd).stop()
        for cwd in directories - self.entries.keys():
            self.entries[cwd] = Worktree(self.pool, cwd, self.changed)

    def branch(self, cwd: str) -> str:
        entry = self.entries.get(cwd)
        return entry.branch if entry else ""

    def stop(self) -> None:
        self.sync(set())
