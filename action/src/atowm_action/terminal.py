"""Attach the Take Action TUI to a private stdio app-server over a Unix socket."""

import asyncio
import json
import re
import signal
import sys
import tempfile
import time
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

from atowm_common import DEFAULT_TERMINAL
from atowm_tools.ipc import request

from atowm_action.codex import app_server, codex_environment, codex_executable
from atowm_action.environment import INHERITED


@dataclass(frozen=True, kw_only=True)
class ActionOptions:
    enable: bool = False
    codexHome: str | None = None
    profile: str | None = None

    def __post_init__(self) -> None:
        if self.codexHome is not None and not Path(self.codexHome).is_absolute():
            raise ValueError("takeAction.codexHome must be absolute")
        if self.profile is not None and not re.fullmatch(r"[a-zA-Z0-9_-]+", self.profile):
            raise ValueError("Invalid Take Action profile")

    def codex(self) -> list[str]:
        return [codex_executable(), *([f"--profile={self.profile}"] if self.profile else [])]

    def resume(self, session: str) -> list[str]:
        env = ["env", f"CODEX_HOME={self.codexHome}"] if self.codexHome else []
        return [DEFAULT_TERMINAL, "--", *env, *self.codex(), "resume", session]


class Attachment:
    """Follow which chat this TUI shows."""

    def __init__(self) -> None:
        self.switches: set[str | int] = set()
        self.session: str | None = None

    def outgoing(self, message: dict[str, Any]) -> None:
        if message.get("method") in ("thread/resume", "thread/start", "thread/fork"):
            self.switches.add(message["id"])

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


async def run(chat: str, options: ActionOptions) -> int:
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
    session = chat
    # Codex starts the request that waits in the chat once the TUI opens it.
    begun = False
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
        attachment = Attachment()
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
                    attachment.outgoing(message)
                    await server.send(data)

            async def receive() -> None:
                nonlocal working, session, begun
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
                            and not begun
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
                    await ui.send(line.decode())
                    params = message.get("params", {})
                    if params.get("threadId") != session:
                        continue
                    match message.get("method"):
                        case "turn/started":
                            begun = True
                            reminder.cancel()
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
                    chat,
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
        sys.exit(asyncio.run(run(str(UUID(sys.argv[1])), ActionOptions(**json.loads(sys.argv[2])))))
    except (asyncio.CancelledError, KeyboardInterrupt):
        sys.exit(130)
