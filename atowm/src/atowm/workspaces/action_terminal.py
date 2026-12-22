"""Attach the Take Action TUI to a private stdio app-server over a Unix socket."""

import asyncio
import json
import signal
import sys
import tempfile
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from atowm_tools.ipc import request
from websockets.asyncio.server import ServerConnection, unix_serve
from websockets.exceptions import ConnectionClosed

from atowm.codex.client import app_server
from atowm.codex.requests import turn_start
from atowm.environment import INHERITED
from atowm.workspaces.action_server import resume_command


@dataclass
class Pending:
    session: str
    skills: list[dict[str, str]]
    ident: str = field(default_factory=lambda: str(uuid4()))
    sent: bool = False


class Attachment:
    """Each connection must resume the staged thread before it can start it."""

    def __init__(self, pending: Pending) -> None:
        self.pending = pending
        self.resume: str | int | None = None
        self.attached = False

    def outgoing(self, message: dict[str, Any]) -> str | None:
        pending = self.pending
        if pending.sent:
            return None
        method = message.get("method")
        thread = message.get("params", {}).get("threadId")
        if method == "thread/resume":
            self.resume = message["id"] if thread == pending.session else None
            self.attached = False
        # The TUI loads history after resume. Its chat widget requests the
        # goal and skills once it has finished hydrating that transcript.
        if self.attached and (
            method == "skills/list" or (method == "thread/goal/get" and thread == pending.session)
        ):
            # Claim before I/O. Reconnecting after a lost reply cannot replay it.
            pending.sent = True
            request = turn_start(threadId=pending.session, input=pending.skills)
            return json.dumps(dict(id=pending.ident, **request))
        return None

    def incoming(self, message: dict[str, Any]) -> None:
        if self.resume is not None and message.get("id") == self.resume and "method" not in message:
            self.resume = None
            thread = message.get("result", {}).get("thread", {})
            self.attached = thread.get("id") == self.pending.session


async def report(events: asyncio.Queue[dict[str, object]]) -> None:
    # A slow or unavailable desktop must never block the app-server stream.
    while True:
        event = await events.get()
        with suppress(OSError, ValueError):
            await asyncio.to_thread(request, event, timeout=3)


async def run(pending: Pending) -> int:
    owner = asyncio.current_task()
    assert owner
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGHUP, signal.SIGTERM):
        loop.add_signal_handler(sig, owner.cancel)
    cwd = Path.cwd()
    events: asyncio.Queue[dict[str, object]] = asyncio.Queue()
    events.put_nowait(dict(op="lock"))
    events.put_nowait(dict(op="remember", command=resume_command(pending.session), cwd=str(cwd)))
    reminder = loop.call_later(
        8, events.put_nowait, dict(op="attention", value="Check the terminal for a startup prompt.")
    )
    working: ServerConnection | None = None

    async def connected(ui: ServerConnection) -> None:
        nonlocal working
        attachment = Attachment(pending)
        async with app_server(cwd) as server:

            async def forward() -> None:
                async for data in ui:
                    start = attachment.outgoing(json.loads(data))
                    await server.send(data)
                    if start:
                        await server.send(start)

            async def receive() -> None:
                nonlocal working
                async for line in server.reader:
                    message = json.loads(line)
                    attachment.incoming(message)
                    if message.get("id") == pending.ident and "method" not in message:
                        reminder.cancel()
                        events.put_nowait(dict(op="ack"))
                        if "error" in message:
                            events.put_nowait(dict(op="failed"))
                            events.put_nowait(dict(op="attention", value=message["error"]["message"]))
                        continue
                    await ui.send(line.decode())
                    params = message.get("params", {})
                    if params.get("threadId") != pending.session:
                        continue
                    match message.get("method"):
                        case "turn/started":
                            working = ui
                            events.put_nowait(dict(op="working"))
                        case "turn/completed" if working is ui:
                            working = None
                            status = params["turn"]["status"]
                            outcome = {"completed": "complete", "interrupted": "stopped"}.get(
                                status, "failed"
                            )
                            events.put_nowait(dict(op=outcome))
                        case "thread/status/changed":
                            if params["status"].get("activeFlags"):
                                events.put_nowait(dict(op="attention", value="Codex needs your input."))
                            else:
                                events.put_nowait(dict(op="ack"))

            try:
                async with asyncio.TaskGroup() as group:
                    copies = [group.create_task(forward()), group.create_task(receive())]
                    _, remaining = await asyncio.wait(copies, return_when=asyncio.FIRST_COMPLETED)
                    for task in remaining:
                        task.cancel()
            except* (ConnectionClosed, OSError):
                pass
            finally:
                # Disconnect tears down this connection's private server. A
                # replacement TUI may already have started a different turn.
                if working is ui:
                    working = None
                    events.put_nowait(dict(op="ack"))
                    events.put_nowait(dict(op="stopped"))

    reporter = asyncio.create_task(report(events))
    try:
        with tempfile.TemporaryDirectory(dir="/tmp") as folder:
            path = str(Path(folder) / "tui")
            async with await unix_serve(connected, path, max_size=None, close_timeout=1):
                tui = await asyncio.create_subprocess_exec(
                    "codex",
                    "--remote",
                    "unix://" + path,
                    "--cd",
                    str(cwd),
                    "resume",
                    pending.session,
                    env={k: v for k, v in INHERITED.items() if not k.startswith("ATOWM_")},
                )
                try:
                    return await tui.wait()
                finally:
                    if tui.returncode is None:
                        with suppress(ProcessLookupError):
                            tui.terminate()
                        await tui.wait()
    finally:
        reminder.cancel()
        reporter.cancel()


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(run(Pending(str(UUID(sys.argv[1])), json.loads(sys.argv[2])))))
    except (asyncio.CancelledError, KeyboardInterrupt):
        sys.exit(130)
