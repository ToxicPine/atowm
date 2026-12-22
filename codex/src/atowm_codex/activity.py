"""One agent reports aggregate activity using its own ordinary ATOWM grant."""

import asyncio
import fcntl
import json
import os
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType

from atowm_common.protocol import RUN_ACTIONS, OutcomeUnknown, valid_text
from atowm_tools.ipc import request


@dataclass(frozen=True)
class Activity:
    state: str
    attention: str = ""


def aggregate(windows: list[Activity]) -> Activity:
    states = {window.state for window in windows}
    state = next((s for s in ("working", "failed", "stopped", "complete") if s in states), "idle")
    return Activity(state, next((w.attention for w in windows if w.attention), ""))


class Reporter:
    """One per TUI, independent of its app-server or SSH connection."""

    def __init__(self) -> None:
        self.activity = Activity("idle")
        self.title = ""
        self.command: list[str] = []
        self.changed = asyncio.Event()
        self.closed = False
        self.peers: dict[asyncio.StreamWriter, Activity] = {}

    def update(self, activity: Activity, title: str, command: list[str]) -> None:
        self.activity, self.title, self.command = activity, title, command
        self.changed.set()

    async def __aenter__(self) -> "Reporter":
        self.runner = asyncio.create_task(self.run())
        return self

    async def __aexit__(
        self, exc: type[BaseException] | None, error: BaseException | None, tb: TracebackType | None
    ) -> None:
        if self.activity.state == "working" or self.activity.attention:
            self.activity = Activity("stopped")
        self.closed = True
        self.changed.set()
        await self.runner

    async def run(self) -> None:
        task, broker = os.getenv("ATOWM_TASK"), os.getenv("ATOWM_SOCKET")
        if not task or not broker or not task.isalnum():
            return
        # The broker lives in a private, per-login runtime directory. The
        # election file serializes binding and unlinking the agent socket.
        path = Path(broker).with_name(f"agents-{task}")
        await self.changed.wait()
        loop = asyncio.get_running_loop()
        handoff = 0.0
        while not self.closed:
            try:
                with path.with_suffix(".election").open("a") as election:
                    try:
                        fcntl.flock(election, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        await self.follow(path)
                        # A crash can close the socket before ATOWM reaps the
                        # terminal and releases its grant.
                        handoff = loop.time() + 3
                    else:
                        await self.lead(path)
            except (OSError, OutcomeUnknown):
                # A peer can lose the race to connect during a handoff.
                await asyncio.sleep(0.25)
            except ValueError:
                # A different controller holds the lock. Wait for new activity.
                if loop.time() < handoff:
                    await asyncio.sleep(0.25)
                elif not self.closed:
                    await self.changed.wait()

    async def follow(self, path: Path) -> None:
        reader, writer = await asyncio.open_unix_connection(path)
        disconnected = asyncio.create_task(reader.read(1))
        disconnected.add_done_callback(lambda _: self.changed.set())
        try:
            # Send the latest snapshot again on every leadership change.
            while not disconnected.done() and not self.closed:
                self.changed.clear()
                data = json.dumps(vars(self.activity)).encode() + b"\n"
                writer.write(data)
                await writer.drain()
                await self.changed.wait()
        finally:
            writer.close()
            disconnected.cancel()
            with suppress(asyncio.CancelledError, OSError):
                await disconnected

    async def receive(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        # Peers can supply only activity. Credentials, titles, paths and
        # resume commands never cross this socket.
        try:
            while line := await reader.readline():
                match json.loads(line):
                    case {"state": str(state), "attention": str(message)} if (
                        state in RUN_ACTIONS and valid_text(message)
                    ):
                        self.peers[writer] = Activity(state, message[:240])
                        self.changed.set()
                    case _:
                        return
        except (OSError, ValueError, RecursionError):
            pass
        finally:
            writer.close()
            self.peers.pop(writer, None)
            self.changed.set()

    async def lead(self, path: Path) -> None:
        self.changed.clear()
        # Leave a manually acquired terminal lock in place on exit.
        try:
            await asyncio.to_thread(request, {"op": "status"}, timeout=3)
            inherited = True
        except OutcomeUnknown:
            raise
        except ValueError:
            inherited = False
            await asyncio.to_thread(request, {"op": "lock"}, timeout=3)
        previous = None
        saved = None
        try:
            server = await asyncio.start_unix_server(self.receive, path, limit=4096)
            try:
                while True:
                    self.changed.clear()
                    windows = list(self.peers.values())
                    if not self.closed or not windows:
                        windows.insert(0, self.activity)
                    current = aggregate(windows)
                    if current != previous:
                        await asyncio.to_thread(publish, current, previous)
                        previous = current
                    if self.title and (self.title, self.command) != saved:
                        saved = self.title, self.command
                        await asyncio.to_thread(remember, self.title, self.command)
                    if self.closed and not self.changed.is_set():
                        break
                    await self.changed.wait()
            finally:
                # Wake the remaining windows so one can take over and the
                # others can resend their current snapshots to it.
                server.close()
                server.close_clients()
                await server.wait_closed()
        finally:
            if not inherited:
                with suppress(ValueError, OSError):
                    await asyncio.to_thread(request, {"op": "unlock"}, timeout=3)


def publish(current: Activity, previous: Activity | None) -> None:
    if previous is None or previous.state != current.state:
        request({"op": current.state}, timeout=3)
    if previous is None or previous.attention != current.attention:
        if current.attention:
            request({"op": "attention", "value": current.attention}, timeout=3)
        else:
            request({"op": "ack"}, timeout=3)


def remember(title: str, command: list[str]) -> None:
    with suppress(ValueError, OSError):
        request({"op": "title", "value": title}, timeout=3)
        request({"op": "remember", "command": command, "cwd": os.getcwd()}, timeout=3)
