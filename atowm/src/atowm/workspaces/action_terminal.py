"""Attach the Take Action TUI to a private stdio app-server over a Unix socket."""

import asyncio
import json
import os
import signal
import sys
import tempfile
import time
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

from atowm_tools.ipc import request

from atowm.codex.client import app_server, codex_environment
from atowm.environment import INHERITED
from atowm.workspaces.action_claim import claim
from atowm.workspaces.action_server import ActionOptions

# The TUI displays its initial prompt. Keep the private draft out of argv
# and use the staged thread ID to scope this single-use instruction.
START = "Start the staged request."


@dataclass
class Pending:
    session: str
    skills: list[dict[str, str]]
    sent: bool = False


class Attachment:
    """Correlate this TUI's session changes and preserve its own turn request IDs."""

    def __init__(self, pending: Pending) -> None:
        self.pending = pending
        self.switches: set[str | int] = set()
        self.session: str | None = None
        self.start_id: str | int | None = None

    def outgoing(self, message: dict[str, Any]) -> bool:
        """Return true only when replacing the initial prompt with staged input."""
        method = message.get("method")
        if method in ("thread/resume", "thread/start", "thread/fork"):
            self.switches.add(message["id"])
        if method != "turn/start":
            return False
        params = message["params"]
        items = params["input"]
        if len(items) != 1 or items[0].get("text") != START:
            return False
        if self.session != self.pending.session or params["threadId"] != self.session:
            raise ValueError("Unexpected thread for staged request")
        if self.pending.sent:
            raise ValueError("The staged request was already sent")
        self.pending.sent = True
        self.start_id = message["id"]
        params["input"] = self.pending.skills
        return True

    def switched(self, message: dict[str, Any]) -> bool:
        ident = message.get("id")
        if "method" in message or ident not in self.switches:
            return False
        self.switches.remove(ident)
        thread = message.get("result", {}).get("thread", {})
        if not thread.get("id") or thread.get("ephemeral") or thread.get("parentThreadId"):
            return False
        self.session = str(UUID(thread["id"]))
        return True


async def report(events: asyncio.Queue[dict[str, object]]) -> None:
    # A slow or unavailable desktop must never block the app-server stream.
    while True:
        event = await events.get()
        with suppress(OSError, ValueError):
            await asyncio.to_thread(request, event, timeout=3)


async def run(pending: Pending, options: ActionOptions) -> int:
    from websockets.asyncio.server import ServerConnection, unix_serve
    from websockets.exceptions import ConnectionClosed

    owner = asyncio.current_task()
    assert owner
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGHUP, signal.SIGTERM):
        loop.add_signal_handler(sig, owner.cancel)
    cwd = Path.cwd()
    events: asyncio.Queue[dict[str, object]] = asyncio.Queue()
    events.put_nowait(dict(op="lock"))
    session = pending.session
    remote = INHERITED.get("ATOWM_TOKEN") == "remote"

    def remember() -> None:
        # The SSH reports broker adds on-remote and binds the original target.
        command = [*options.codex(), "resume", session] if remote else options.resume(session)
        events.put_nowait(dict(op="remember", command=command, cwd=str(cwd)))

    remember()
    reminder = loop.call_later(
        8, events.put_nowait, dict(op="attention", value="Check the terminal for a startup prompt.")
    )
    working: ServerConnection | None = None

    async def connected(ui: ServerConnection) -> None:
        nonlocal working
        attachment = Attachment(pending)
        started = time.monotonic()

        def sign_in(*, rejected: bool) -> None:
            if remote:
                events.put_nowait(dict(op="attention", value="Sign in to Codex on the remote host."))
            else:
                events.put_nowait(dict(op="codex-sign-in", rejected=rejected, started=started))

        async with app_server(cwd, options.codexHome) as server:

            async def forward() -> None:
                nonlocal started
                async for data in ui:
                    message = json.loads(data)
                    if message.get("method") == "turn/start":
                        started = time.monotonic()
                    try:
                        changed = attachment.outgoing(message)
                    except ValueError as error:
                        await ui.send(
                            json.dumps(
                                dict(id=message["id"], error=dict(code=-32602, message=str(error)))
                            )
                        )
                        continue
                    await server.send(json.dumps(message) if changed else data)

            async def receive() -> None:
                nonlocal working, session
                needs_login = False
                async for line in server.reader:
                    message = json.loads(line)
                    # The TUI can stop at its login screen before sending turn/start.
                    result = message.get("result")
                    if (
                        isinstance(result, dict)
                        and "requiresOpenaiAuth" in result
                        and "account" in result
                    ):
                        server.requires_openai_auth = result["requiresOpenaiAuth"] is True
                        if (
                            server.requires_openai_auth
                            and not result.get("account")
                            and not pending.sent
                            and not needs_login
                        ):
                            reminder.cancel()
                            needs_login = True
                            sign_in(rejected=False)
                    if attachment.switched(message) and attachment.session != session:
                        assert attachment.session
                        session = attachment.session
                        needs_login = False
                        if working is ui:
                            working = None
                            events.put_nowait(dict(op="stopped"))
                        events.put_nowait(dict(op="ack"))
                        remember()
                    if (
                        attachment.start_id is not None
                        and message.get("id") == attachment.start_id
                        and "method" not in message
                    ):
                        attachment.start_id = None
                        reminder.cancel()
                        needs_login = False
                        events.put_nowait(dict(op="ack"))
                        if "error" in message:
                            events.put_nowait(dict(op="failed"))
                            error = message["error"]
                            needs_login = server.login_required(error)
                            if needs_login:
                                sign_in(rejected=True)
                            else:
                                events.put_nowait(dict(op="attention", value=error["message"]))
                    await ui.send(line.decode())
                    params = message.get("params", {})
                    if params.get("threadId") != session:
                        continue
                    match message.get("method"):
                        case "turn/started":
                            if needs_login:
                                needs_login = False
                                events.put_nowait(dict(op="ack"))
                            working = ui
                            events.put_nowait(dict(op="working"))
                        case "turn/completed" if working is ui:
                            working = None
                            status = params["turn"]["status"]
                            outcome = {"completed": "complete", "interrupted": "stopped"}.get(
                                status, "failed"
                            )
                            events.put_nowait(dict(op=outcome))
                            if outcome == "failed" and server.login_required(
                                params["turn"].get("error") or {}
                            ):
                                needs_login = True
                                sign_in(rejected=True)
                        case "thread/status/changed" if not needs_login:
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
                    *options.codex(),
                    "--remote",
                    "unix://" + path,
                    "--cd",
                    str(cwd),
                    "resume",
                    pending.session,
                    START,
                    env=codex_environment(options.codexHome),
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
        args = sys.argv[1:]
        if args[0] in ("--claim", "--resume"):
            mode = args.pop(0)
            session = str(UUID(args[0]))
            try:
                first = claim(session)
            except (OSError, ValueError, KeyError, TypeError) as error:
                with suppress(OSError, ValueError):
                    request(dict(op="lock"), timeout=3)
                    request(
                        dict(op="attention", value="Could not open the chat. Check the terminal."),
                        timeout=3,
                    )
                raise SystemExit(
                    f"Could not open the staged chat. Try History again. {error}"
                ) from error
            if mode == "--resume" or not first:
                # History or a delayed second launch must never replay the prompt.
                command = [*ActionOptions().codex(), "resume", session]
                os.execvp(command[0], command)
        pending = Pending(str(UUID(args[0])), json.loads(args[1]))
        sys.exit(asyncio.run(run(pending, ActionOptions(**json.loads(args[2])))))
    except (asyncio.CancelledError, KeyboardInterrupt):
        sys.exit(130)
