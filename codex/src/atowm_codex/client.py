"""Run an ordinary local Codex or connect the TUI to a shared SSH app-server."""

import asyncio
import json
import os
import signal
import socket
import sys
import tempfile
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from atowm_viewer import Target, ssh_environment
from websockets.asyncio.client import unix_connect
from websockets.asyncio.connection import Connection
from websockets.asyncio.server import unix_serve
from websockets.exceptions import ConnectionClosed

from .hooks import EVENTS, AppServerHooks, Message, Reports


@asynccontextmanager
async def child(
    argv: list[str], *, peer: int | None = None, env: dict[str, str] | None = None
) -> AsyncIterator[asyncio.subprocess.Process]:
    proc = await asyncio.create_subprocess_exec(*argv, stdin=peer, stdout=peer, env=env)
    try:
        yield proc
    finally:
        if proc.returncode is None:
            with suppress(ProcessLookupError):
                proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), 3)
            except TimeoutError:
                proc.kill()
                await proc.wait()


def target() -> Target | None:
    dest = os.getenv("ATOWM_SSH_DESTINATION")
    if not dest:
        return None
    port = os.getenv("ATOWM_SSH_PORT")
    path = os.getenv("ATOWM_REMOTE_PATH", "")
    if (
        dest.startswith("-")
        or not dest.isprintable()
        or (path and (not path.startswith("/") or not path.isprintable()))
    ):
        raise ValueError("Expected an SSH destination and absolute remote directory")
    if port and (not port.isdecimal() or not 0 < int(port) < 65536):
        raise ValueError("Invalid SSH port")
    return Target(dest, int(port) if port else None, path)


@asynccontextmanager
async def tunnel(host: Target) -> AsyncIterator[tuple[str, socket.socket]]:
    # The remote helper replies with the resolved cwd, then execs Codex's byte
    # proxy. No TCP listener, SSH forwarding permissions or remote token needed.
    argv = host.ssh_args(command="atowm-codex-server")
    local, peer = socket.socketpair()
    with local, peer:
        async with child(argv, peer=peer.fileno(), env=ssh_environment()):
            peer.close()
            local.setblocking(False)
            line = b""
            async with asyncio.timeout(30):
                # Send path data on stdin so it never passes through a login shell.
                await asyncio.get_running_loop().sock_sendall(
                    local, json.dumps(host.path).encode() + b"\n"
                )
                while not line.endswith(b"\n"):
                    part = await asyncio.get_running_loop().sock_recv(local, 8192)
                    if not part or len(line) + len(part) > 32768:
                        raise OSError("Could not start the Codex SSH backend")
                    line += part
            cwd = json.loads(line)
            if not isinstance(cwd, str) or not cwd.startswith("/") or not cwd.isprintable():
                raise ValueError("Invalid SSH working directory")
            yield cwd, local


async def relay(ui: Connection, stream: socket.socket, emit: Callable[[Message], object]) -> None:
    hooks = AppServerHooks(emit)

    async def copy(source: Connection, destination: Connection) -> None:
        async for data in source:
            # A new protocol field must never block the actual client.
            with suppress(ValueError, TypeError, KeyError, AttributeError, RecursionError):
                hooks.observe(source is ui, data)
            await destination.send(data)

    try:
        async with unix_connect(sock=stream, max_size=None, close_timeout=1) as server:
            async with asyncio.TaskGroup() as group:
                tasks = [group.create_task(copy(ui, server)), group.create_task(copy(server, ui))]
                _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in pending:
                    task.cancel()
    finally:
        if hooks.turn:
            hooks.event("Interrupt")


async def remote(host: Target, path: str, emit: Callable[[Message], object]) -> int:
    async with tunnel(host) as (cwd, first):
        ready = [first]

        async def connected(ui: Connection) -> None:
            try:
                if ready:
                    await relay(ui, ready.pop(), emit)
                else:
                    # Codex may reconnect or open an auxiliary connection.
                    async with tunnel(host) as (_, stream):
                        await relay(ui, stream, emit)
            except* (ConnectionClosed, OSError, TimeoutError):
                await ui.close(1011, "Codex SSH connection closed")

        async with await unix_serve(connected, path, max_size=None, close_timeout=1):
            argv = ["codex", "--remote", "unix://" + path, "--cd", cwd, *sys.argv[1:]]
            async with child(argv, env=ssh_environment()) as proc:
                return await proc.wait()


def local_argv() -> list[str]:
    # Keep hooks scoped to this process even on installations that auto-start
    # a daemon. Session flags form a separate layer from the user's hooks.
    argv = ["codex", "--no-daemon"]
    for event in EVENTS:
        argv.extend(
            [
                "-c",
                f'hooks.{event}=[{{hooks=[{{type="command",command="atowm-codex-hook",timeout=3}}]}}]',
            ]
        )
    return argv


async def local(path: str, emit: Callable[[Message], object]) -> int:
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as channel:
        channel.bind(path)
        channel.setblocking(False)
        loop = asyncio.get_running_loop()

        def receive() -> None:
            with suppress(ValueError, BlockingIOError):
                emit(json.loads(channel.recv(65536)))

        loop.add_reader(channel, receive)
        try:
            async with child(
                local_argv() + sys.argv[1:], env=dict(os.environ, ATOWM_CODEX_EVENTS=path)
            ) as proc:
                return await proc.wait()
        finally:
            loop.remove_reader(channel)


async def run(host: Target | None) -> int:
    current = asyncio.current_task()
    assert current
    for sig in (signal.SIGHUP, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(sig, current.cancel)
    reports = Reports(remote=host is not None)
    queue: asyncio.Queue[Message | None] = asyncio.Queue()

    async def consume() -> None:
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), 1 if reports.transcript else None)
            except TimeoutError:
                await asyncio.to_thread(reports.check_failure)
                continue
            if event is None:
                break
            await asyncio.to_thread(reports.handle, event)
        await asyncio.to_thread(reports.close)

    with tempfile.TemporaryDirectory(dir="/tmp", prefix="at-codex-") as folder:
        path = str(Path(folder) / "client")
        worker = asyncio.create_task(consume())
        try:
            if host:
                return await remote(host, path, queue.put_nowait)
            return await local(path, queue.put_nowait)
        finally:
            queue.put_nowait(None)
            await worker


def main() -> None:
    try:
        host = target()
        if not host and not (os.getenv("ATOWM_SOCKET") and os.getenv("ATOWM_TOKEN")):
            os.execvp("codex", ["codex", *sys.argv[1:]])
        sys.exit(asyncio.run(run(host)))
    except (OSError, ValueError) as error:
        sys.exit(f"atowm-codex: {error}")
    except (asyncio.CancelledError, KeyboardInterrupt):
        sys.exit(130)
