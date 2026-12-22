"""Attach each OpenCode TUI to a local or SSH service."""

import asyncio
import json
import os
import re
import secrets
import shlex
import signal
import sys
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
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


async def connect(
    target: Target, plugin: Path, folder: Path, proxy: asyncio.StreamWriter, token: str,
) -> None:
    control = str(folder / "ssh")
    script = (plugin / "connect.sh").read_text()
    command = target.ssh_args(
        "-M", "-oControlPersist=no", control=control, command="sh -c " + shlex.quote(script),
    )
    env = ssh_environment()
    pipe = asyncio.subprocess.PIPE
    connected = False
    while True:
        # SIGKILL can leave both sockets behind in this window's private directory.
        Path(control).unlink(missing_ok=True)
        (folder / "service").unlink(missing_ok=True)
        stderr = asyncio.subprocess.DEVNULL if connected else None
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
                    "-O", "forward", "-L", f"{folder}/service:127.0.0.1:{address[1]}",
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
                config = dict(directory=directory, password=password, token=token)
                proxy.write(json.dumps(config).encode() + b"\n")
                await proxy.drain()
                connected = True
            await ssh.wait()
        except (OSError, ValueError, TimeoutError):
            if not connected:
                raise
        finally:
            await stop(ssh)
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
    target: Target | None, plugin: Path, folder: Path, env: dict[str, str],
) -> AsyncIterator[tuple[list[str], list[asyncio.Task]]]:
    if not target:
        # The local CLI starts and reconnects to its own service by default.
        yield [], []
        return
    token = secrets.token_urlsafe(32)
    proxy = await asyncio.create_subprocess_exec(
        plugin / "node", plugin / "proxy.mjs", cwd=folder, env=ssh_environment(),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, start_new_session=True,
    )
    assert proxy.stdin and proxy.stdout
    tunnel = asyncio.create_task(connect(target, plugin, folder, proxy.stdin, token))
    ready = asyncio.create_task(proxy.stdout.readline())
    closed = asyncio.create_task(proxy.wait())
    tasks = {tunnel, ready, closed}
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        if tunnel.done():
            tunnel.result()
        if not ready.done() or not (url := ready.result().decode().strip()):
            raise OSError("OpenCode proxy failed to start")
        env["OPENCODE_PASSWORD"] = token
        yield ["--server", url], [tunnel, closed]
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await stop(proxy)


async def interactive(target: Target | None, plugin: Path, args: list[str]) -> int:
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
            env = ssh_environment() | {"ATOWM_AGENT_HOOK": path}
            install_tui(plugin, env)
            async with (
                await asyncio.start_unix_server(window.receive, path, limit=8192),
                backend(target, plugin, folder, env) as (flags, watchers),
            ):
                ui = await asyncio.create_subprocess_exec(
                    "opencode", *flags, *args, env=env, cwd=folder if target else None,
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


def launch() -> None:
    _, plugin, *args = sys.argv[1:]
    target = Target.from_environment()
    # Subcommands such as "run" resolve files against the invoking process's
    # cwd, so keep those on the host. Only the interactive UI runs locally.
    if (args and not args[0].startswith("-")) or args == ["--report"]:
        return main()
    if not target and (not os.getenv("ATOWM_TOKEN") or not os.getenv("ATOWM_SOCKET")):
        return main()
    sys.exit(asyncio.run(interactive(target, Path(plugin), args)))


if __name__ == "__main__":
    try:
        launch()
    except (OSError, ValueError, TimeoutError) as error:
        sys.exit(f"atowm-opencode: {error or 'SSH startup timed out'}")
    except (asyncio.CancelledError, KeyboardInterrupt):
        sys.exit(130)
