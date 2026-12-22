"""Keep agent reporters on the desktop, including for zmx sessions."""

import asyncio
import json
import os
import re
import signal
import socket
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from uuid import UUID

from atowm_common import DEFAULT_TERMINAL
from atowm_common.protocol import RUN_ACTIONS, valid_text
from atowm_viewer import Target
from atowm_viewer.terminal import Closed, Login, hangup, interact

from .activity import Activity, Reporter

# The plugin renews active snapshots every five seconds. Allow several missed
# heartbeats before assuming SSH returned to a shell without the old process.
REPORT_TIMEOUT = 20


@dataclass(frozen=True)
class Agent:
    name: str
    launcher: str
    cli: str
    resume: str

    def accepts(self, session: str) -> bool:
        if self.cli == "opencode":
            return bool(re.fullmatch(r"ses_[A-Za-z0-9_-]{1,128}", session))
        return bool(re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", session))


OPENCODE = Agent("OpenCode", "atowm-opencode", "opencode", "--session")
CLAUDE = Agent("Claude Code", "atowm-claude", "claude", "--resume")
ANTIGRAVITY = Agent("Antigravity", "atowm-antigravity", "agy", "--conversation")


def update(reporter: Reporter, agent: Agent, data: object, *, legacy: bool = False) -> None:
    match data:
        case {
            "session": str(session),
            "title": str(title),
            "state": str(state),
            "approval": bool(approval),
        } if agent.accepts(session) and state in RUN_ACTIONS and valid_text(title):
            # The remote end supplies no executable, arguments, path or local token.
            program = agent.cli if legacy else agent.launcher
            command = [program, agent.resume, session]
            # An ordinary SSH shell's relay already wraps the remote command.
            if os.getenv("ATOWM_TOKEN") != "remote":
                command = [DEFAULT_TERMINAL, "--", *command]
            reporter.update(
                Activity(state, f"{agent.name} needs your approval." if approval else ""),
                " ".join(title.split())[:160],
                command,
            )
        case _:
            raise ValueError("Invalid agent activity")


async def local_reports() -> None:
    # Only the local plugin may identify a replacement. Never accept a window
    # ID in an activity report from the remote machine.
    window_id = os.getenv("ATOWM_OPENCODE_WINDOW")
    async with Reporter(window_id=UUID(window_id) if window_id else None) as reporter:
        while line := await asyncio.to_thread(sys.stdin.buffer.readline):
            with suppress(ValueError, RecursionError):
                update(reporter, OPENCODE, json.loads(line), legacy=True)


async def remote_reports(agent: Agent, listener: socket.socket, stop: threading.Event) -> None:
    loop = asyncio.get_running_loop()
    expiry: asyncio.TimerHandle | None = None

    def expire() -> None:
        reporter.update(Activity("stopped"), reporter.title, reporter.command)

    async def receive(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        nonlocal expiry
        try:
            async with asyncio.timeout(3):
                update(reporter, agent, json.loads(await reader.readline()))
                if expiry:
                    expiry.cancel()
                if reporter.activity.state == "working" or reporter.activity.attention:
                    expiry = loop.call_later(REPORT_TIMEOUT, expire)
                writer.write(b"ok\n")
                await writer.drain()
        except (OSError, ValueError, RecursionError):
            pass
        finally:
            writer.close()

    async with (
        Reporter() as reporter,
        await asyncio.start_unix_server(receive, sock=listener, limit=8192),
    ):
        try:
            await asyncio.to_thread(stop.wait)
        finally:
            if expiry:
                expiry.cancel()


def remote(agent: Agent, target: Target, program: tuple[str, ...]) -> None:
    # Reuse the terminal's reconnect loop and stable zmx forward, but terminate
    # the agent channel here. It cannot reach the desktop control socket.
    login = Login(target, True, program)
    with tempfile.TemporaryDirectory(dir="/tmp") as folder, socket.socket(socket.AF_UNIX) as listener:
        path = folder + "/reports"
        listener.bind(path)
        listener.listen()
        stop = threading.Event()
        with ThreadPoolExecutor(1) as worker:
            future = worker.submit(asyncio.run, remote_reports(agent, listener, stop))
            previous = signal.signal(signal.SIGHUP, hangup)
            try:
                interact(login, path)
            except (Closed, KeyboardInterrupt):
                login.close()
            finally:
                signal.signal(signal.SIGHUP, previous)
                stop.set()
                future.result()
