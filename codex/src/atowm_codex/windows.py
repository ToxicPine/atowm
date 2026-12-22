"""Discover live agent windows in the private, per-login runtime directory."""

import asyncio
import fcntl
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO
from uuid import UUID

from atowm_common.protocol import RUN_ACTIONS, valid_text


@dataclass(frozen=True)
class Activity:
    state: str
    attention: str = ""

    def on_exit(self) -> "Activity":
        return Activity("stopped") if self.state == "working" or self.attention else self


def aggregate(windows: list[Activity]) -> Activity:
    states = {window.state for window in windows}
    state = next((s for s in ("working", "failed", "stopped", "complete") if s in states), "idle")
    return Activity(state, next((w.attention for w in windows if w.attention), ""))


def try_lock(fd: int, mode: int = fcntl.LOCK_EX) -> bool:
    try:
        fcntl.flock(fd, mode | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False


@contextmanager
def join(folder: Path, window_id: UUID) -> Iterator["Window"]:
    folder.mkdir(mode=0o700, exist_ok=True)
    pipe = folder / "changes"
    with suppress(FileExistsError):
        os.mkfifo(pipe, 0o600)
    with (folder / "election").open("a") as election:
        fd = os.open(pipe, os.O_RDWR | os.O_NONBLOCK)
        window = Window(folder, window_id, election.fileno(), fd)
        try:
            yield window
        finally:
            window.leave()
            os.close(fd)


class Window:
    """One locked snapshot per TUI. Only activity crosses window boundaries."""

    def __init__(self, folder: Path, window_id: UUID, election: int, changes: int) -> None:
        self.folder = folder
        self.election = election
        self.changes = changes
        self.path = folder / f"{window_id.hex}.json"
        self.stream: BinaryIO | None = None
        self.last: Activity | None = None

    def notify(self) -> None:
        # One unread byte suffices to request a full scan.
        with suppress(BlockingIOError):
            os.write(self.changes, b".")

    @contextmanager
    def elect(self, changed: asyncio.Event) -> Iterator[bool]:
        """Only the elected window reads notifications and talks to ATOWM."""
        if not try_lock(self.election):
            yield False
            return

        def wake() -> None:
            with suppress(BlockingIOError):
                os.read(self.changes, 65536)
            changed.set()

        loop = asyncio.get_running_loop()
        loop.add_reader(self.changes, wake)
        try:
            yield True
        finally:
            loop.remove_reader(self.changes)
            fcntl.flock(self.election, fcntl.LOCK_UN)

    def write(self, activity: Activity) -> None:
        if self.last == activity:
            return

        # Replace the previous snapshot only once the new one is complete
        # and locked. Process death releases the lock even after SIGKILL.
        pending = self.path.with_suffix(".tmp")
        if self.last is None:
            # A killed helper may have left a partial write behind.
            pending.unlink(missing_ok=True)
        stream = pending.open("xb")
        try:
            fcntl.flock(stream, fcntl.LOCK_EX)
            stream.write(json.dumps(vars(activity)).encode())
            stream.flush()
            self.replace_snapshot(pending, activity)
        except BaseException:
            stream.close()
            pending.unlink(missing_ok=True)
            raise
        if self.stream:
            self.stream.close()
        self.stream = stream
        self.last = activity
        self.notify()

    def replace_snapshot(self, pending: Path, activity: Activity) -> None:
        # Keep the check and unlink in clear_departed from racing a replacement
        # at the same path. Helpers never hold this lock while talking to ATOWM.
        with (self.folder / "updates").open("a") as updates:
            fcntl.flock(updates, fcntl.LOCK_EX)
            if activity.state == "working":
                # Replaying a snapshot after a crash continues the existing turn.
                new_turn = self.last.state != "working" if self.last else not self.path.exists()
                if new_turn:
                    self.clear_departed()
            pending.replace(self.path)

    def leave(self) -> None:
        if self.stream:
            if self.last and self.last.state in ("complete", "idle"):
                self.path.unlink(missing_ok=True)
            self.stream.close()
            self.notify()

    def clear_departed(self) -> None:
        # Keep stopped and failed outcomes across handoffs until a new turn.
        # A live writer always holds an exclusive lock on its current inode.
        for path in self.folder.glob("*.json"):
            with suppress(FileNotFoundError), path.open("rb") as stream:
                if try_lock(stream.fileno(), fcntl.LOCK_SH) and same_file(stream, path):
                    path.unlink()

    def collect(self) -> Activity:
        assert self.last
        windows = [self.last]
        for path in sorted(self.folder.glob("*.json")):
            if path != self.path:
                with suppress(FileNotFoundError, ValueError, RecursionError):
                    windows.append(read_snapshot(path))
        return aggregate(windows)


def same_file(stream: BinaryIO, path: Path) -> bool:
    try:
        return os.path.samestat(os.fstat(stream.fileno()), path.stat())
    except FileNotFoundError:
        return False


def read_snapshot(path: Path) -> Activity:
    while True:
        with path.open("rb") as stream:
            departed = try_lock(stream.fileno(), fcntl.LOCK_SH)
            # A concurrent replacement releases the old inode. Read the new
            # snapshot instead of mistaking that for a process exit.
            if departed and not same_file(stream, path):
                continue
            match json.load(stream):
                case {"state": str(state), "attention": str(message)} if (
                    state in RUN_ACTIONS and valid_text(message)
                ):
                    activity = Activity(state, message[:240])
                    return activity.on_exit() if departed else activity
                case _:
                    raise ValueError("Invalid agent snapshot")
