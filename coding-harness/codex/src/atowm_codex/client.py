"""Attach each workspace TUI to a local or SSH Codex daemon."""

import asyncio
import os
import shlex
import signal
import socket
import sys
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from atowm_harness.activity import Activity, Reporter
from atowm_viewer import Target, ssh_environment
from websockets.asyncio.client import unix_connect
from websockets.asyncio.connection import Connection
from websockets.asyncio.server import unix_serve
from websockets.exceptions import ConnectionClosed

from .hooks import ConnectionState, Hooks, PendingTurn


@asynccontextmanager
async def child(argv: list[str], peer: int | None = None) -> AsyncIterator[asyncio.subprocess.Process]:
    proc = await asyncio.create_subprocess_exec(*argv, stdin=peer, stdout=peer, env=ssh_environment())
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


@asynccontextmanager
async def tunnel(host: Target | None) -> AsyncIterator[tuple[str, socket.socket]]:
    script = Path(__file__).with_name("connect.sh").read_text()
    argv = host.ssh_args(command="sh -c " + shlex.quote(script)) if host else ["sh", "-c", script]
    directory = host.path if host else os.getcwd()
    if not directory.isprintable():
        raise ValueError("Invalid workspace directory")
    local, peer = socket.socketpair()
    with local, peer:
        async with child(argv, peer.fileno()):
            peer.close()
            local.setblocking(False)
            line = b""
            async with asyncio.timeout(30):
                # Send path data on stdin so it never passes through a login shell.
                await asyncio.get_running_loop().sock_sendall(local, directory.encode() + b"\n")
                while not line.endswith(b"\n"):
                    part = await asyncio.get_running_loop().sock_recv(local, 8192)
                    if not part or len(line) + len(part) > 32768:
                        raise OSError("Could not start the Codex app-server")
                    line += part
            cwd = line[:-1].decode()
            if not cwd.startswith("/") or not cwd.isprintable():
                raise ValueError("Invalid Codex working directory")
            yield cwd, local


async def relay(ui: Connection, stream: socket.socket, hooks: Hooks) -> None:
    connection = ConnectionState()

    async def copy(source: Connection, destination: Connection) -> None:
        async for data in source:
            # Reporting must never interrupt the app-server transport.
            with suppress(ValueError, TypeError, KeyError, AttributeError, RecursionError):
                if hooks.observe(connection, source is ui, data):
                    continue
            await destination.send(data)
            if source is ui and (start := hooks.start_pending(connection)):
                await destination.send(start)

    try:
        async with unix_connect(sock=stream, max_size=None, close_timeout=1) as server:
            async with asyncio.TaskGroup() as group:
                tasks = [group.create_task(copy(ui, server)), group.create_task(copy(server, ui))]
                _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in pending:
                    task.cancel()
    finally:
        hooks.disconnected(connection)


async def run(host: Target | None, initial: PendingTurn | None = None) -> int:
    current = asyncio.current_task()
    assert current
    for sig in (signal.SIGHUP, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(sig, current.cancel)
    async with Reporter() as reporter, tunnel(host) as (cwd, first):
        hooks = Hooks(reporter.update, initial)

        def check_startup() -> None:
            if initial and not hooks.session:
                reporter.update(
                    Activity("idle", "Check the Codex terminal for a startup prompt."), "", []
                )

        with tempfile.TemporaryDirectory(dir="/tmp") as folder:
            path = str(Path(folder) / "client")
            ready = [first]

            async def connected(ui: Connection) -> None:
                try:
                    if ready:
                        await relay(ui, ready.pop(), hooks)
                    else:
                        # Codex may reconnect or open an auxiliary connection.
                        async with tunnel(host) as (_, stream):
                            await relay(ui, stream, hooks)
                except* (ConnectionClosed, OSError, TimeoutError):
                    await ui.close(1011, "Codex connection closed")

            reminder = asyncio.get_running_loop().call_later(8, check_startup) if initial else None
            try:
                async with await unix_serve(connected, path, max_size=None, close_timeout=1):
                    args = ["resume", initial.session] if initial else sys.argv[1:]
                    argv = ["codex", "--remote", "unix://" + path, "--cd", cwd, *args]
                    async with child(argv) as proc:
                        return await proc.wait()
            finally:
                if reminder:
                    reminder.cancel()
                # A tunnel can disappear mid-turn. Only TUI exit ends reporting.
                hooks.finish()


def main() -> None:
    try:
        host = Target.from_environment()
        managed = os.getenv("ATOWM_SOCKET") and os.getenv("ATOWM_TOKEN")
        # Keep local CLI commands and custom flag combinations on the native CLI.
        first = sys.argv[1] if len(sys.argv) > 1 else ""
        cli = first.startswith("-") or first in (
            "exec e review login logout mcp plugin app-server remote-control completion "
            "update doctor sandbox debug queue archive delete migrate-rollouts migrate-nfs-db "
            "unarchive exec-server features help".split()
        )
        if not host and (not managed or cli):
            os.execvp("codex", ["codex", *sys.argv[1:]])
        sys.exit(asyncio.run(run(host)))
    except (OSError, ValueError) as error:
        sys.exit(f"atowm-codex: {error}")
    except (asyncio.CancelledError, KeyboardInterrupt):
        sys.exit(130)
