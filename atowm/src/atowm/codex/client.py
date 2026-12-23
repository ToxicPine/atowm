"""Private, short-lived Codex stdio connections. One operation per worker."""

import asyncio
import json
import shutil
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from functools import cache
from pathlib import Path
from typing import Any
from uuid import uuid4

from atowm.codex import requests
from atowm.environment import INHERITED


class SignedOut(ValueError):
    def __init__(
        self,
        message: str = "Sign in to Codex and try again.",
        *,
        rejected: bool = False,
        started: float | None = None,
    ) -> None:
        super().__init__(message)
        self.rejected = rejected
        self.started = time.monotonic() if started is None else started


def unauthorized(error: dict[str, Any]) -> bool:
    info = error.get("codexErrorInfo")
    if info == "unauthorized" or error.get("code") == 401:
        return True
    if isinstance(info, dict) and any(
        isinstance(detail, dict) and detail.get("httpStatusCode") == 401 for detail in info.values()
    ):
        return True
    # Some JSON-RPC failures only carry the upstream status in the message.
    return "401 Unauthorized" in error.get("message", "")


@cache
def codex_executable() -> str:
    # Packaged sessions provide the pinned CLI under a dedicated name. Keep
    # a portable command in History and support running from a source checkout.
    packaged = "atowm-action-codex"
    return packaged if shutil.which(packaged, path=INHERITED.get("PATH", "")) else "codex"


def codex_environment(home: str | None) -> dict[str, str]:
    # Keep the workspace's controller grant in the parent. Codex tools and
    # subprocesses should never inherit it.
    env = {k: v for k, v in INHERITED.items() if not k.startswith("ATOWM_")}
    if home is not None:
        env["CODEX_HOME"] = home
    return env


@asynccontextmanager
async def app_server(cwd: Path, home: str | None = None) -> AsyncIterator["Server"]:
    proc = await asyncio.create_subprocess_exec(
        codex_executable(),
        "app-server",
        "--stdio",
        cwd=cwd,
        env=codex_environment(home),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        limit=64 * 1024 * 1024,
    )
    assert proc.stdin and proc.stdout
    try:
        yield Server(proc.stdin, proc.stdout)
    finally:
        # EOF lets the server flush the staged thread before the TUI resumes it.
        proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), 3)
        except TimeoutError:
            with suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()


class Server:
    def __init__(self, writer: asyncio.StreamWriter, reader: asyncio.StreamReader) -> None:
        self.writer, self.reader = writer, reader
        self.requires_openai_auth = False

    def login_required(self, error: dict[str, Any]) -> bool:
        return self.requires_openai_auth and unauthorized(error)

    async def send(self, data: str | bytes) -> None:
        raw = data.encode() if isinstance(data, str) else data
        self.writer.write(raw + b"\n")
        await self.writer.drain()

    async def receive(self) -> dict[str, Any]:
        line = await self.reader.readline()
        if not line:
            raise ValueError("Codex app-server exited. Check your Codex installation and login.")
        message = json.loads(line)
        if "method" in message and "id" in message:
            raise ValueError("Codex requested interaction during preparation")
        return message

    async def call(self, request: dict[str, object]) -> dict[str, Any]:
        ident = str(uuid4())
        await self.send(json.dumps(dict(id=ident, **request)))
        while (reply := await self.receive()).get("id") != ident:
            pass
        if "error" in reply:
            if self.login_required(reply["error"]):
                raise SignedOut(rejected=True)
            raise ValueError(reply["error"]["message"])
        return reply["result"]

    async def require_access(self) -> None:
        account = await self.call(requests.account_read(refreshToken=False))
        required = account.get("requiresOpenaiAuth")
        if not isinstance(required, bool):
            raise ValueError("Could not check Codex sign-in.")
        self.requires_openai_auth = required
        if required and not account.get("account"):
            raise SignedOut()

    async def answer(self, session: str, turn: str) -> str:
        answer = ""
        while True:
            message = await self.receive()
            params = message.get("params", {})
            if params.get("threadId") != session:
                continue
            if message.get("method") == "item/completed" and params.get("turnId") == turn:
                item = params["item"]
                if item["type"] == "agentMessage":
                    answer = item["text"]
            if message.get("method") == "turn/completed" and params["turn"]["id"] == turn:
                if params["turn"]["status"] != "completed" or not answer:
                    error = params["turn"].get("error") or {}
                    if self.login_required(error):
                        raise SignedOut(rejected=True)
                    raise ValueError(error.get("message") or "Codex could not resolve the request")
                return answer


def run[T](
    cwd: Path, operation: Callable[[Server], Awaitable[T]], *, home: str | None = None, timeout: int = 25
) -> T:
    """Initialize a private server for a blocking call outside the GTK thread."""

    async def request() -> T:
        async with asyncio.timeout(timeout), app_server(cwd, home) as server:
            await server.call(
                requests.initialize(
                    clientInfo=dict(name="atowm", version="1"),
                    capabilities=dict(experimentalApi=True),
                )
            )
            await server.send('{"method":"initialized"}')
            return await operation(server)

    started = time.monotonic()
    try:
        return asyncio.run(request())
    except SignedOut as error:
        error.started = started
        raise
    except FileNotFoundError as error:
        raise ValueError("Install the Codex CLI to continue.") from error
    except TimeoutError as error:
        raise ValueError("Codex took too long to respond.") from error
