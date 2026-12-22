"""Run the native OpenCode TUI against a private server on the SSH host."""

import asyncio
import json
import re
import secrets
import shlex
import signal
import socket
import sys
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from atowm_harness.activity import Reporter
from atowm_harness.plugins import PluginSession, main
from atowm_harness.reports import OPENCODE
from atowm_viewer import Target, ssh_environment
from atowm_viewer.terminal import choose


async def stop(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is None:
        with suppress(ProcessLookupError):
            proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), 3)
        except TimeoutError:
            proc.kill()
            await proc.wait()


@asynccontextmanager
async def tunnel(
    target: Target, plugin: Path, folder: Path,
) -> AsyncIterator[tuple[str, str, asyncio.subprocess.Process]]:
    control = str(folder / "ssh")
    script = (plugin / "connect.sh").read_text()
    command = target.ssh_args(
        "-M", "-oControlPersist=no", control=control, command="sh -c " + shlex.quote(script),
    )
    password = secrets.token_urlsafe(32)
    env = ssh_environment()
    pipe = asyncio.subprocess.PIPE
    ssh = await asyncio.create_subprocess_exec(
        *command, stdin=pipe, stdout=pipe, env=env, start_new_session=True,
    )
    try:
        assert ssh.stdin and ssh.stdout
        ssh.stdin.write(f"{target.path}\n{folder}\n{password}\n".encode())
        async with asyncio.timeout(30):
            ready = await ssh.stdout.readline()
            if not ready:
                raise OSError("Could not start OpenCode on the SSH host")
            # Only forward a loopback port, even if the host sends an unexpected URL.
            match json.loads(ready):
                case {"url": str(url)} if address := re.fullmatch(r"http://127\.0\.0\.1:([0-9]{1,5})", url):
                    port = int(address[1])
                case _:
                    raise ValueError("Invalid OpenCode server address")
            if not 0 < port <= 65535:
                raise ValueError("Invalid OpenCode server port")
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                local = sock.getsockname()[1]
            # Install the forward on the connection that owns this exact server.
            forward = target.ssh_args(
                "-O", "forward", "-L", f"127.0.0.1:{local}:127.0.0.1:{port}",
                control=control, mode="probe",
            )
            add = await asyncio.create_subprocess_exec(*forward, env=env, stdin=asyncio.subprocess.DEVNULL)
            try:
                if await add.wait():
                    raise OSError("Could not forward the OpenCode server")
            finally:
                await stop(add)
        yield f"http://127.0.0.1:{local}", password, ssh
    finally:
        if ssh.stdin:
            ssh.stdin.close()
        with suppress(TimeoutError):
            await asyncio.wait_for(ssh.wait(), 3)
        await stop(ssh)


async def hybrid(target: Target, plugin: Path, args: list[str]) -> int | str:
    """Return the client exit code, or the last session ID if the tunnel dropped."""
    current = asyncio.current_task()
    assert current
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGHUP, signal.SIGTERM):
        loop.add_signal_handler(sig, current.cancel)
    async with Reporter() as reporter:
        window = PluginSession(OPENCODE, reporter, None)
        with tempfile.TemporaryDirectory(dir="/tmp") as temp:
            folder = Path(temp).resolve()
            # Give the client its own discovery directory. Never use a local
            # home or checkout as the initial directory on the server.
            plugins = folder / ".opencode/plugins"
            plugins.mkdir(parents=True)
            (plugins / "atowm").symlink_to(plugin / "tui")
            path = str(folder / "hooks")
            async with (
                await asyncio.start_unix_server(window.receive, path, limit=8192),
                tunnel(target, plugin, folder) as (url, password, ssh),
            ):
                env = ssh_environment() | {"OPENCODE_PASSWORD": password, "ATOWM_AGENT_HOOK": path}
                ui = await asyncio.create_subprocess_exec(
                    "opencode", "--server", url, *args, env=env, cwd=folder,
                )
                loop.add_signal_handler(signal.SIGINT, lambda: None)
                try:
                    async with asyncio.TaskGroup() as tasks:
                        client = tasks.create_task(ui.wait())
                        server = tasks.create_task(ssh.wait())
                        _, pending = await asyncio.wait((client, server), return_when=asyncio.FIRST_COMPLETED)
                        for task in pending:
                            task.cancel()
                    if client.cancelled():
                        return window.session
                    status = client.result()
                    return status if status >= 0 else 128 - status
                finally:
                    await stop(ui)


def launch() -> None:
    _, plugin, *args = sys.argv[1:]
    target = Target.from_environment()
    # Subcommands such as "run" resolve files against the invoking process's
    # cwd, so keep those on the host. Only the interactive UI runs locally.
    if not target or (args and not args[0].startswith("-")) or args == ["--report"]:
        return main()
    session = ""
    if len(args) >= 2 and args[0] in (OPENCODE.resume, "-s") and OPENCODE.accepts(args[1]):
        session = args[1]
    while True:
        result = asyncio.run(hybrid(target, Path(plugin), args))
        if isinstance(result, int):
            sys.exit(result)
        # A second disconnect can happen before the next turn sends an event.
        session = result or session
        print("OpenCode SSH connection closed.", file=sys.stderr)
        if choose(("Enter", "Resume session" if session else "Reconnect")) != "enter":
            sys.exit(1)
        # An interrupted prompt may already have reached the host.
        args = [OPENCODE.resume, session] if session else []


if __name__ == "__main__":
    try:
        launch()
    except (OSError, ValueError, TimeoutError) as error:
        sys.exit(f"atowm-opencode: {error or 'SSH startup timed out'}")
    except (asyncio.CancelledError, KeyboardInterrupt):
        sys.exit(130)
