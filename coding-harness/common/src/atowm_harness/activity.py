"""One agent reports aggregate activity using its own ordinary ATOWM grant."""

import asyncio
import os
from contextlib import suppress
from pathlib import Path
from types import TracebackType
from uuid import UUID, uuid4

from atowm_common.protocol import OutcomeUnknown
from atowm_tools.ipc import request

from .windows import Activity as Activity
from .windows import Window, join, same_file

# Notifications handle normal changes. A bounded wait also catches SIGKILL,
# a released manual lock and a broker that reaps a terminal late.
RECHECK = 2.0


def control(op: str, **fields: object) -> object:
    return request({"op": op, **fields}, timeout=3)


class Grant:
    """Distinguish an agent's lock from a manual lock on the same terminal."""

    def __init__(self, broker: Path, task: str, folder: Path) -> None:
        self.lock = broker.with_name(f"{task}.lock")
        self.marker = folder / "owned"

    def owned(self) -> bool:
        # The broker creates a fresh empty file for each grant. A hard link
        # identifies that exact lifetime across crashes without storing a token.
        try:
            return self.marker.samefile(self.lock)
        except FileNotFoundError:
            return False

    def acquire(self) -> bool:
        try:
            control("status")
            return self.owned()
        except OutcomeUnknown:
            raise
        except ValueError:
            pass

        try:
            control("lock")
        except OutcomeUnknown:
            # Only proceed if the broker confirms our token now owns the lock.
            control("status")
        try:
            self.marker.unlink(missing_ok=True)
            self.marker.hardlink_to(self.lock)
        except OSError:
            control("unlock")
            raise
        return True

    def release(self) -> None:
        if self.owned():
            control("unlock")
        self.marker.unlink(missing_ok=True)


class Publisher:
    """Send only changes while we hold the same controller grant."""

    def __init__(self) -> None:
        self.previous: Activity | None = None
        self.saved: tuple[str, list[str]] | None = None

    def publish(self, current: Activity, title: str, command: list[str]) -> None:
        if not self.previous or self.previous.state != current.state:
            control(current.state)
        if not self.previous or self.previous.attention != current.attention:
            if current.attention:
                control("attention", value=current.attention)
            else:
                control("ack")
        self.previous = current
        if title and self.saved != (title, command):
            with suppress(ValueError, OSError):
                control("title", value=title)
                control("remember", command=command, cwd=os.getcwd())
                self.saved = title, command


class Reporter:
    """One per TUI, independent of its app-server or SSH connection."""

    def __init__(self, *, window_id: UUID | None = None) -> None:
        self.window_id = window_id or uuid4()
        self.activity = Activity("idle")
        self.title = ""
        self.command: list[str] = []
        self.changed = asyncio.Event()
        self.closed = False

    def update(self, activity: Activity, title: str, command: list[str]) -> None:
        self.activity, self.title, self.command = activity, title, command
        self.changed.set()

    async def __aenter__(self) -> "Reporter":
        self.runner = asyncio.create_task(self.run())
        return self

    async def __aexit__(
        self, exc: type[BaseException] | None, error: BaseException | None, tb: TracebackType | None
    ) -> None:
        self.activity = self.activity.on_exit()
        self.closed = True
        self.changed.set()
        await self.runner

    async def wait(self) -> None:
        with suppress(TimeoutError):
            await asyncio.wait_for(self.changed.wait(), RECHECK)

    async def run(self) -> None:
        task, broker = os.getenv("ATOWM_TASK"), os.getenv("ATOWM_SOCKET")
        if not broker:
            return
        await self.changed.wait()
        if self.closed and not self.command:
            return
        if os.getenv("ATOWM_TOKEN") == "remote":
            await self.relay()
        elif task and task.isalnum():
            folder = Path(broker).with_name(f"agents-{task}")
            grant = Grant(Path(broker), task, folder)
            # Losing the runtime directory during desktop shutdown must not
            # interrupt the TUI or mask its exit status.
            with suppress(OSError), join(folder, self.window_id) as window:
                await self.share(window, grant)

    async def share(self, window: Window, grant: Grant) -> None:
        released = False
        while True:
            self.changed.clear()
            # After manual unlock, let a peer take over. A fresh turn or a
            # new grant makes this window eligible again.
            if released and self.activity == window.last and not grant.lock.exists():
                if self.closed:
                    return
                await self.wait()
                continue

            window.write(self.activity)
            released = False
            with window.elect(self.changed) as elected:
                # A foreign controller can outlive the agent election.
                # Leave our snapshot visible and retry on the timer.
                if elected:
                    with suppress(OSError, ValueError):
                        await self.lead(window, grant)
                        released = True
            if self.closed:
                return
            await self.wait()

    async def lead(self, window: Window, grant: Grant) -> None:
        publisher = Publisher()
        acquired = await asyncio.to_thread(grant.acquire)
        try:
            # Holding the inode open detects unlock/relock even on a quiet
            # workspace, without periodically sending status requests to GTK.
            with grant.lock.open("rb") as lock:
                while same_file(lock, grant.lock):
                    self.changed.clear()
                    window.write(self.activity)
                    # Unlock can race any operation in a report. Recheck the
                    # grant before retrying, just as we do after a quiet wait.
                    current = window.collect()
                    with suppress(OSError, ValueError):
                        await asyncio.to_thread(publisher.publish, current, self.title, self.command)
                    if self.closed and not self.changed.is_set():
                        return
                    await self.wait()
        finally:
            if acquired:
                await asyncio.to_thread(grant.release)

    async def relay(self) -> None:
        """Ordinary SSH shells have a single-window relay and no workspace ID."""
        publisher = Publisher()
        while True:
            self.changed.clear()
            try:
                await asyncio.to_thread(control, "lock")
                await asyncio.to_thread(publisher.publish, self.activity, self.title, self.command)
            except OutcomeUnknown:
                # The SSH relay cannot inspect ownership. Do not blindly
                # replay an individual command whose reply was lost.
                if self.closed:
                    return
                await self.changed.wait()
                continue
            except (OSError, ValueError):
                if self.closed:
                    return
                await self.wait()
                continue
            if self.closed and not self.changed.is_set():
                return
            await self.changed.wait()
