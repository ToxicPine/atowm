"""Keep the OpenCode reporter on the desktop, including for zmx sessions."""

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
from uuid import UUID

from atowm_common import DEFAULT_TERMINAL
from atowm_common.protocol import RUN_ACTIONS, valid_text
from atowm_viewer import Target
from atowm_viewer.terminal import Closed, Login, hangup, interact

from atowm_harness.activity import Activity, Reporter

# The plugin renews active snapshots every five seconds. Allow several missed
# heartbeats before assuming SSH returned to a shell without the old process.
REPORT_TIMEOUT = 20


def update(reporter: Reporter, line: bytes, *, remote: bool) -> None:
    match json.loads(line):
        case {
            "session": str(session),
            "title": str(title),
            "state": str(state),
            "approval": bool(approval),
        } if (
            re.fullmatch(r"ses_[A-Za-z0-9_-]{1,128}", session)
            and state in RUN_ACTIONS
            and valid_text(title)
        ):
            # The remote end supplies no executable, arguments, path or local token.
            program = "atowm-opencode" if remote else "opencode"
            reporter.update(
                Activity(state, "OpenCode needs your approval." if approval else ""),
                " ".join(title.split())[:160],
                [DEFAULT_TERMINAL, "--", program, "--session", session],
            )
        case _:
            raise ValueError("Invalid OpenCode activity")


async def local_reports() -> None:
    # Only the local plugin may identify a replacement. Never accept a window
    # ID in an activity report from the remote machine.
    window_id = os.getenv("ATOWM_OPENCODE_WINDOW")
    async with Reporter(window_id=UUID(window_id) if window_id else None) as reporter:
        while line := await asyncio.to_thread(sys.stdin.buffer.readline):
            with suppress(ValueError, RecursionError):
                update(reporter, line, remote=False)


async def remote_reports(listener: socket.socket, stop: threading.Event) -> None:
    loop = asyncio.get_running_loop()
    expiry: asyncio.TimerHandle | None = None

    def expire() -> None:
        reporter.update(Activity("stopped"), reporter.title, reporter.command)

    async def receive(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        nonlocal expiry
        try:
            async with asyncio.timeout(3):
                update(reporter, await reader.readline(), remote=True)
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


def main() -> None:
    if sys.argv[1:] == ["--report"]:
        return asyncio.run(local_reports())
    target = Target.from_environment()
    if not target:
        os.execvp("opencode", ["opencode", *sys.argv[1:]])
    # Reuse the terminal's reconnect loop and stable zmx forward, but terminate
    # the agent channel here. It cannot reach the desktop control socket.
    login = Login(target, True, ("env", "ATOWM_OPENCODE=1", "opencode", *sys.argv[1:]))
    with tempfile.TemporaryDirectory(dir="/tmp") as folder, socket.socket(socket.AF_UNIX) as listener:
        path = folder + "/reports"
        listener.bind(path)
        listener.listen()
        stop = threading.Event()
        with ThreadPoolExecutor(1) as worker:
            future = worker.submit(asyncio.run, remote_reports(listener, stop))
            previous = signal.signal(signal.SIGHUP, hangup)
            try:
                interact(login, path)
            except (Closed, KeyboardInterrupt):
                login.close()
            finally:
                signal.signal(signal.SIGHUP, previous)
                stop.set()
                future.result()


if __name__ == "__main__":
    main()
