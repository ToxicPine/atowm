"""Attach each OpenCode TUI to a local or SSH service."""

import asyncio
import hashlib
import json
import os
import posixpath
import re
import secrets
import shlex
import signal
import sys
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from dataclasses import replace
from pathlib import Path

import json5
from atowm_harness.activity import Reporter
from atowm_harness.plugins import PluginSession, main
from atowm_harness.reports import OPENCODE
from atowm_viewer import Target, ssh_environment


async def stop(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is None:
        with suppress(ProcessLookupError):
            proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), 3)
        except TimeoutError:
            proc.kill()
            await proc.wait()


async def forward_failed(reader: asyncio.StreamReader, path: Path) -> None:
    # Ignore late errors from a previous forward.
    while line := await reader.readline():
        if line == f"{path}\n".encode():
            break


async def connect(
    target: Target, plugin: Path, folder: Path, proxy: asyncio.subprocess.Process, token: str,
    ready: asyncio.Future[str],
) -> None:
    assert proxy.stdin and proxy.stdout
    control = str(folder / "ssh")
    script = (plugin / "connect.sh").read_text()
    command = target.ssh_args(
        "-M", "-oControlPersist=no", control=control, command="sh -c " + shlex.quote(script),
    )
    env = ssh_environment()
    pipe = asyncio.subprocess.PIPE
    generation = 0
    while True:
        # A killed SSH master may leave its control socket behind.
        Path(control).unlink(missing_ok=True)
        socket_path = folder / f"service-{generation + 1}"
        stderr = asyncio.subprocess.DEVNULL if generation else None
        ssh = await asyncio.create_subprocess_exec(
            *command, stdin=pipe, stdout=pipe, stderr=stderr, env=env, start_new_session=True,
        )
        try:
            assert ssh.stdin and ssh.stdout
            ssh.stdin.write(f"{target.path}\n".encode())
            async with asyncio.timeout(30):
                directory = (await ssh.stdout.readline()).decode().removesuffix("\n")
                url = (await ssh.stdout.readline()).decode().strip()
                password = (await ssh.stdout.readline()).decode().removesuffix("\n")
                if not directory.startswith("/") or not directory.isprintable() or not password:
                    raise OSError("Could not start OpenCode on the SSH host")
                address = re.fullmatch(r"http://127\.0\.0\.1:([0-9]{1,5})", url)
                if not address or not 0 < int(address[1]) <= 65535:
                    raise ValueError("Expected a loopback OpenCode service")
                forward = target.ssh_args(
                    "-O", "forward", "-L", f"{socket_path}:127.0.0.1:{address[1]}",
                    control=control, mode="probe",
                )
                add = await asyncio.create_subprocess_exec(
                    *forward, env=env, stdin=asyncio.subprocess.DEVNULL, stderr=stderr,
                )
                try:
                    if await add.wait():
                        raise OSError("Could not forward the OpenCode service")
                finally:
                    await stop(add)
                generation += 1
                config = dict(
                    directory=directory, password=password, token=token, socketPath=str(socket_path),
                )
                proxy.stdin.write(json.dumps(config).encode() + b"\n")
                await proxy.stdin.drain()
                if not ready.done():
                    address_line = await proxy.stdout.readline()
                    if not address_line:
                        raise OSError("OpenCode proxy failed to start")
                    ready.set_result(address_line.decode().strip())
            # A dead service can leave a healthy SSH connection behind.
            async with asyncio.TaskGroup() as tasks:
                watchers = [
                    tasks.create_task(ssh.wait()),
                    tasks.create_task(forward_failed(proxy.stdout, socket_path)),
                ]
                _, pending = await asyncio.wait(watchers, return_when=asyncio.FIRST_COMPLETED)
                for task in pending:
                    task.cancel()
        except (OSError, ValueError, TimeoutError):
            if not ready.done():
                raise
        finally:
            await stop(ssh)
            socket_path.unlink(missing_ok=True)
        # Only reconnect the transport. The TUI owns the event subscription
        # and stays alive, so neither a prompt nor a command is replayed.
        await asyncio.sleep(2)


def install_tui(plugin: Path, env: dict[str, str]) -> None:
    # OpenCode merges CLI config objects but replaces arrays. Preserve the
    # effective plugin list when adding this window's observer.
    config = Path(env.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "opencode"
    file = Path(env.get("OPENCODE_CONFIG_DIR") or config) / "cli.json"
    content = json5.loads(env.get("OPENCODE_CLI_CONFIG_CONTENT") or "{}")
    if not isinstance(content, dict):
        raise ValueError("Invalid OpenCode CLI configuration")
    if "plugins" not in content and file.is_file():
        settings = json5.loads(file.read_text())
        if isinstance(settings, dict):
            content["plugins"] = settings.get("plugins", [])
    plugins = content.setdefault("plugins", [])
    if not isinstance(plugins, list):
        raise ValueError("Expected a list of OpenCode TUI plugins")
    plugins.append(str(plugin / "tui"))
    env["OPENCODE_CLI_CONFIG_CONTENT"] = json.dumps(content)


@asynccontextmanager
async def backend(
    target: Target | None, plugin: Path, folder: Path, env: dict[str, str], cwd: Path | None,
    *, managed: bool = True,
) -> AsyncIterator[tuple[list[str], list[asyncio.Task]]]:
    if not target and managed:
        # Start the shared service without this window's credentials. OpenCode
        # captures the TUI environment separately for each local session.
        service = await asyncio.create_subprocess_exec(
            "opencode", "service", "start", env=ssh_environment(),
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
        )
        try:
            if await service.wait():
                raise OSError("Could not start the local OpenCode service")
        finally:
            await stop(service)
    if not target:
        yield [], []
        return
    token = secrets.token_urlsafe(32)
    proxy = await asyncio.create_subprocess_exec(
        plugin / "node", plugin / "proxy.mjs", cwd=cwd, env=ssh_environment(),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, start_new_session=True,
    )
    assert proxy.stdin and proxy.stdout
    ready = asyncio.get_running_loop().create_future()
    tunnel = asyncio.create_task(connect(target, plugin, folder, proxy, token, ready))
    closed = asyncio.create_task(proxy.wait())
    tasks = {tunnel, ready, closed}
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        if tunnel.done():
            tunnel.result()
        if not ready.done():
            raise OSError("OpenCode proxy failed to start")
        env["OPENCODE_PASSWORD"] = token
        yield ["--server", ready.result()], [tunnel, closed]
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await stop(proxy)


async def interactive(target: Target | None, plugin: Path, args: list[str], *, managed: bool = True) -> int:
    current = asyncio.current_task()
    assert current
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGHUP, signal.SIGTERM):
        loop.add_signal_handler(sig, current.cancel)
    async with Reporter() as reporter:
        window = PluginSession(OPENCODE, reporter, None)
        with tempfile.TemporaryDirectory(dir="/tmp") as temp:
            folder = Path(temp).resolve()
            path = str(folder / "hooks")
            env = (ssh_environment() if target else os.environ) | {"ATOWM_AGENT_HOOK": path}
            cwd = None
            if target:
                # OpenCode keys tab history by local cwd. Keep that identity
                # stable per remote workspace and the sockets private per window.
                cache = Path(env.get("XDG_CACHE_HOME") or Path.home() / ".cache")
                identity = f"{target.endpoint.uri}\0{target.path}"
                cwd = cache / "atowm/opencode" / hashlib.sha256(identity.encode()).hexdigest()
                cwd.mkdir(mode=0o700, parents=True, exist_ok=True)
            install_tui(plugin, env)
            async with (
                await asyncio.start_unix_server(window.receive, path, limit=8192),
                backend(target, plugin, folder, env, cwd, managed=managed) as (flags, watchers),
            ):
                ui = await asyncio.create_subprocess_exec(
                    "opencode", *flags, *args, env=env, cwd=cwd,
                )
                loop.add_signal_handler(signal.SIGINT, lambda: None)
                try:
                    client = asyncio.create_task(ui.wait())
                    await asyncio.wait([client, *watchers], return_when=asyncio.FIRST_COMPLETED)
                    if not client.done():
                        raise OSError("OpenCode proxy exited")
                    status = client.result()
                    return status if status >= 0 else 128 - status
                finally:
                    await stop(ui)


# OpenCode 2 accepts a positional directory as well as global flags before a
# subcommand. Only remove a directory when translating it into an SSH path.
COMMANDS = frozenset(
    "upgrade update uninstall acp api debug auth login mcp plugin models stats mini run "
    "session service reload machine pair serve".split()
)


def route(target: Target | None, args: list[str]) -> tuple[Target | None, list[str], bool] | None:
    managed = True
    tokens = iter(enumerate(args))
    for index, arg in tokens:
        if arg in ("--standalone", "--server") or arg.startswith("--server="):
            managed = False
        if arg in ("--session", "-s", "--prompt", "-p", "--server"):
            next(tokens, None)
            continue
        if arg == "--":
            index, arg = next(tokens, (len(args), ""))
            if not arg:
                break
        elif arg.startswith("-"):
            continue
        elif arg in COMMANDS:
            return None
        if target:
            directory = target.path if arg == "." else posixpath.join(target.path, arg)
            if not directory.isprintable():
                raise ValueError("Invalid remote directory")
            target = replace(target, path=directory)
            args = args[:index] + args[index + 1:]
        break
    return target, args, managed


def launch() -> None:
    _, plugin, *args = sys.argv[1:]
    target = Target.from_environment()
    if args == ["--report"] or (not target and (not os.getenv("ATOWM_TOKEN") or not os.getenv("ATOWM_SOCKET"))):
        return main()
    if args in (["--version"], ["--help"], ["-h"]):
        os.execvp("opencode", ["opencode", *args])
    selected = route(target, args)
    if selected is None:
        return main()
    target, args, managed = selected
    sys.exit(asyncio.run(interactive(target, Path(plugin), args, managed=managed)))


if __name__ == "__main__":
    try:
        launch()
    except (OSError, ValueError, TimeoutError) as error:
        sys.exit(f"atowm-opencode: {error or 'SSH startup timed out'}")
    except (asyncio.CancelledError, KeyboardInterrupt):
        sys.exit(130)
