"""Run a native plugin and keep one reporter alive for the lifetime of its TUI."""

import asyncio
import json
import os
import signal
import sys
import tempfile
from contextlib import suppress

from atowm_common.protocol import RUN_ACTIONS, valid_text
from atowm_viewer import Target

from .activity import Reporter
from .reports import ANTIGRAVITY, CLAUDE, OPENCODE, Agent, local_reports, remote, update


class Forwarder:
    """Retry only the newest snapshot, including a turn that finished offline."""

    def __init__(self, path: str) -> None:
        self.path = path
        self.pending: asyncio.Task[None] | None = None
        self.changed = asyncio.Event()

    def send(self, line: bytes, active: bool) -> None:
        self.line, self.active = line, active
        self.changed.set()
        if not self.pending or self.pending.done():
            self.pending = asyncio.create_task(self.renew())

    async def renew(self) -> None:
        # Serialize writes so an older report cannot overtake its replacement.
        while True:
            self.changed.clear()
            line, active = self.line, self.active
            try:
                async with asyncio.timeout(3):
                    reader, writer = await asyncio.open_unix_connection(self.path, limit=64)
                    try:
                        writer.write(line)
                        await writer.drain()
                        if await reader.readline() != b"ok\n":
                            raise OSError("Missing acknowledgement")
                    finally:
                        writer.close()
            except (OSError, ValueError):
                delay = 3
            else:
                if not active and not self.changed.is_set():
                    return
                delay = 5
            with suppress(TimeoutError):
                await asyncio.wait_for(self.changed.wait(), delay)


class PluginSession:
    def __init__(self, agent: Agent, reporter: Reporter, forwarder: Forwarder | None) -> None:
        self.agent, self.reporter, self.forwarder = agent, reporter, forwarder
        self.session = self.title = ""
        self.state = "idle"

    def event(self, session: str, state: str, title: str = "") -> None:
        if not self.agent.accepts(session) or not valid_text(title):
            return
        if state == "start":
            if session != self.session:
                self.session = session
                self.title = " ".join(title.split())[:72] or self.agent.name
            state = "working"
        elif session != self.session or self.state not in ("working", "waiting"):
            return
        if state not in (*RUN_ACTIONS, "waiting"):
            return
        if title and self.agent == OPENCODE:
            self.title = " ".join(title.split())[:160] or self.title
        self.state = state
        snapshot = dict(
            session=session,
            title=self.title,
            state="working" if state == "waiting" else state,
            approval=state == "waiting",
        )
        if self.forwarder:
            self.forwarder.send(json.dumps(snapshot).encode() + b"\n", snapshot["state"] == "working")
        else:
            update(self.reporter, self.agent, snapshot)

    async def receive(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            async with asyncio.timeout(2):
                match json.loads(await reader.readline()):
                    case [str(session), str(state), str(title)]:
                        self.event(session, state, title)
        except (OSError, ValueError, RecursionError):
            pass
        finally:
            writer.close()


def configure(agent: Agent, plugin: str, env: dict[str, str]) -> list[str]:
    if agent == CLAUDE:
        return ["--plugin-dir", plugin]
    if agent == ANTIGRAVITY:
        # agy discovers .agents/plugins in each added workspace root.
        return ["--add-dir", plugin]
    # A shared background server would inherit only the first window's socket.
    if not env.get("OPENCODE_CONFIG"):
        env["OPENCODE_CONFIG"] = plugin + "/opencode.json"
    else:
        import json5

        # OpenCode accepts comments and trailing commas in inline settings.
        try:
            config = json5.loads(env.get("OPENCODE_CONFIG_CONTENT") or "{}")
        except ValueError:
            # Leave raw substitutions and diagnostics to OpenCode.
            return ["--standalone"]
        if isinstance(config, dict) and isinstance(config.setdefault("plugins", []), list):
            config["plugins"].append(plugin)
            env["OPENCODE_CONFIG_CONTENT"] = json.dumps(config)
    return ["--standalone"]


async def run(agent: Agent, plugin: str, args: list[str], forwarded: bool) -> int:
    forwarder = Forwarder(os.environ["ATOWM_SOCKET"]) if forwarded else None
    async with Reporter() as reporter:
        window = PluginSession(agent, reporter, forwarder)
        with tempfile.TemporaryDirectory(dir="/tmp") as folder:
            path = folder + "/hooks"
            env = os.environ | {"ATOWM_AGENT_HOOK": path}
            env.pop("ATOWM_AGENT_FORWARD", None)
            flags = configure(agent, plugin, env)
            async with await asyncio.start_unix_server(window.receive, path, limit=8192):
                proc = await asyncio.create_subprocess_exec(agent.cli, *flags, *args, env=env)
                loop = asyncio.get_running_loop()
                for sig in (signal.SIGHUP, signal.SIGTERM):
                    loop.add_signal_handler(sig, proc.send_signal, sig)
                # The TUI handles Ctrl+C itself, including cancellation of one turn.
                loop.add_signal_handler(signal.SIGINT, lambda: None)
                status = await proc.wait()
                if window.state in ("working", "waiting"):
                    window.event(window.session, "failed" if 0 < status < 128 else "stopped")
                if forwarder and forwarder.pending:
                    with suppress(TimeoutError):
                        await asyncio.wait_for(forwarder.pending, 3)
                return status if status >= 0 else 128 - status


def main() -> None:
    cli, plugin, *args = sys.argv[1:]
    agent = next(a for a in (OPENCODE, CLAUDE, ANTIGRAVITY) if a.cli == cli)
    if agent == OPENCODE and args == ["--report"]:
        return asyncio.run(local_reports())
    if target := Target.from_environment():
        return remote(agent, target, ("env", "ATOWM_AGENT_FORWARD=1", agent.launcher, *args))
    if not os.getenv("ATOWM_SOCKET") or not os.getenv("ATOWM_TOKEN"):
        os.execvp(cli, [cli, *args])
    forwarded = os.getenv("ATOWM_TOKEN") == "remote" and os.getenv("ATOWM_AGENT_FORWARD") == "1"
    sys.exit(asyncio.run(run(agent, plugin, args, forwarded)))


if __name__ == "__main__":
    main()
