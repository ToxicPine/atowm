import asyncio
import json
import os
import socket
import subprocess
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from atowm_codex.client import child, local_argv, relay, run, tunnel
from atowm_codex.hooks import AppServerHooks, Message, Reports
from atowm_viewer import Target
from websockets.asyncio.client import unix_connect
from websockets.asyncio.connection import Connection
from websockets.asyncio.server import unix_serve


class Hooks(unittest.TestCase):
    def test_interleaved_clients(self) -> None:
        a, b = str(uuid4()), str(uuid4())
        reports = Reports()
        with patch.object(reports, "send", return_value=True) as send:
            first, other = AppServerHooks(reports.handle), AppServerHooks(Mock())
            for client, ident in ((first, a), (other, b)):
                thread_info = dict(id=ident, ephemeral=False)
                client.observe(False, json.dumps(dict(id=0, result={"thread": thread_info})))
                params = {"threadId": ident, "input": [{"type": "text", "text": "Fix\n  tabs"}]}
                client.observe(True, json.dumps(dict(id=1, method="turn/start", params=params)))
                client.observe(False, json.dumps(dict(id=1, result={"turn": {"id": "turn"}})))
            for extra in (dict(ephemeral=True), dict(ephemeral=False, parentThreadId=a)):
                ident = str(uuid4())
                thread = dict(id=ident, **extra)
                first.observe(False, json.dumps(dict(id=2, result={"thread": thread})))
                params = {"threadId": ident, "input": [{"text": "Generate a title"}]}
                first.observe(True, json.dumps(dict(id=3, method="turn/start", params=params)))
                first.observe(False, json.dumps(dict(id=3, result={"turn": {"id": "auxiliary"}})))
            send.assert_any_call("title", value="Fix tabs")
            send.assert_any_call(
                "remember", cwd=os.getcwd(), command=["kitty", "--", "atowm-codex", "resume", a]
            )
            for thread in (b, a):
                first.observe(
                    False,
                    json.dumps(
                        dict(
                            id=4,
                            method="item/commandExecution/requestApproval",
                            params={"threadId": thread, "turnId": "turn"},
                        )
                    ),
                )
            for thread, turn in ((b, "turn"), (a, "old"), (a, "turn")):
                first.observe(
                    False,
                    json.dumps(
                        dict(
                            method="turn/completed",
                            params={"threadId": thread, "turn": {"id": turn, "status": "completed"}},
                        )
                    ),
                )
            self.assertEqual(
                [c.args[0] for c in send.call_args_list],
                ["lock", "title", "remember", "working", "attention", "ack", "complete"],
            )

    def test_failed_lock_and_lost_connection(self) -> None:
        reports = Reports()
        event = dict(hook_event_name="UserPromptSubmit", session_id=str(uuid4()), turn_id="a")
        with patch.object(reports, "send", return_value=False) as send:
            reports.handle(event)
            send.assert_called_once_with("lock")
            send.return_value = True
            reports.handle(event)
            reports.close()
            send.assert_called_with("stopped")

    def test_native_hook(self) -> None:
        with (
            tempfile.TemporaryDirectory(dir="/tmp") as folder,
            socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as receiver,
        ):
            path = folder + "/events"
            receiver.bind(path)
            receiver.settimeout(1)
            session = str(uuid4())
            transcript = Path(folder) / "session.jsonl"
            transcript.write_bytes(b"previous turn\n")
            for agent, file in (("subagent", str(transcript)), (None, None), (None, str(transcript))):
                event = dict(
                    session_id=session,
                    turn_id="t",
                    hook_event_name="UserPromptSubmit",
                    cwd=folder,
                    prompt="hello",
                    agent_id=agent,
                    transcript_path=file,
                )
                subprocess.run(
                    ["atowm-codex-hook"],
                    input=json.dumps(event).encode(),
                    env=dict(os.environ, ATOWM_CODEX_EVENTS=path),
                    check=True,
                )
            report = Reports()
            with patch.object(report, "send", return_value=True) as send:
                report.handle(json.loads(receiver.recv(8192)))
                self.assertEqual(report.transcript, str(transcript))
                self.assertEqual(report.offset, transcript.stat().st_size)
                send.assert_any_call(
                    "remember", cwd=folder, command=["kitty", "--", "atowm-codex", "resume", session]
                )
                for kind in ("PermissionRequest", "Interrupt"):
                    report.handle(dict(session_id=session, turn_id="t", hook_event_name=kind))
                self.assertEqual(
                    [c.args[0] for c in send.call_args_list[-3:]], ["attention", "ack", "stopped"]
                )
            receiver.setblocking(False)
            with self.assertRaises(BlockingIOError):
                receiver.recv(1)

    def test_failure_at_exit_ignores_previous_and_incomplete_events(self) -> None:
        reports = Reports()
        with (
            tempfile.TemporaryDirectory() as root,
            patch.object(reports, "send", return_value=True) as send,
        ):
            transcript = Path(root) / "session.jsonl"
            reports.handle(
                dict(
                    hook_event_name="UserPromptSubmit",
                    session_id=str(uuid4()),
                    turn_id="current",
                    transcript=str(transcript),
                )
            )
            error = dict(type="task_complete", error={"message": "HTTP 400"})
            transcript.write_text(
                "\n".join(
                    json.dumps(dict(type="event_msg", payload=dict(error, turn_id=turn)))
                    for turn in ("old", "current")
                )
            )
            reports.check_failure()
            send.assert_called_with("working")
            with transcript.open("a") as stream:
                stream.write("\n")
            reports.close()
            send.assert_called_with("failed")


async def rpc(client: Connection, ident: int, method: str, **params: object) -> Message:
    await client.send(json.dumps(dict(id=ident, method=method, params=params)))
    while True:
        reply = json.loads(await asyncio.wait_for(client.recv(), 15))
        if reply.get("id") == ident:
            if "error" in reply:
                raise AssertionError(reply["error"])
            return reply["result"]


class SharedServer(unittest.IsolatedAsyncioTestCase):
    async def test_failed_turn_while_local_client_stays_open(self) -> None:
        session = str(uuid4())
        failed = asyncio.Event()
        loop = asyncio.get_running_loop()

        def report(op: str, **fields: object) -> bool:
            if op == "failed":
                loop.call_soon_threadsafe(failed.set)
            return True

        async def local(path: str, emit: Callable[[Message], object]) -> int:
            transcript = Path(path).with_name("session.jsonl")
            transcript.touch()
            start = dict(session_id=session, turn_id="first", transcript=str(transcript))
            emit(dict(start, hook_event_name="UserPromptSubmit", prompt="Test"))
            emit(dict(start, hook_event_name="PermissionRequest"))
            # A model error ends the turn without a Stop hook. The client remains open.
            error = dict(type="task_complete", error={"message": "HTTP 400"})
            transcript.write_text(
                json.dumps(dict(type="event_msg", payload=dict(error, turn_id="first"))) + "\n"
            )
            await asyncio.wait_for(failed.wait(), 5)
            emit(dict(start, hook_event_name="UserPromptSubmit", turn_id="second"))
            emit(dict(start, hook_event_name="Stop", turn_id="second"))
            return 0

        with (
            patch("atowm_codex.client.local", local),
            patch.object(Reports, "send", side_effect=report) as send,
        ):
            self.assertEqual(await run(None), 0)
            self.assertEqual(
                [c.args[0] for c in send.call_args_list],
                [
                    "lock",
                    "title",
                    "remember",
                    "working",
                    "attention",
                    "ack",
                    "failed",
                    "lock",
                    "working",
                    "complete",
                ],
            )

    async def test_local_config_preserves_user_hooks(self) -> None:
        with tempfile.TemporaryDirectory(dir="/tmp") as root, patch.dict(os.environ, CODEX_HOME=root):
            path = str(Path(root) / "control.sock")
            config = Path(root) / "hooks.json"
            saved = '{"hooks":{"Stop":[{"hooks":[{"type":"command","command":"echo existing"}]}]}}'
            config.write_text(saved)
            async with child([*local_argv(), "app-server", "--listen", "unix://" + path]) as proc:
                async with asyncio.timeout(10):
                    while not Path(path).exists():
                        self.assertIsNone(proc.returncode)
                        await asyncio.sleep(0.02)
                async with unix_connect(path) as client:
                    await rpc(
                        client,
                        1,
                        "initialize",
                        clientInfo=dict(name="test", version="1"),
                        capabilities={"experimentalApi": True},
                    )
                    await client.send('{"method":"initialized"}')
                    result = await rpc(client, 2, "hooks/list", cwds=[root])
                    commands = [h.get("command") for h in result["data"][0]["hooks"]]
                    self.assertIn("echo existing", commands, result)
                    self.assertEqual(commands.count("atowm-codex-hook"), 5, result)
                    self.assertEqual(config.read_text(), saved)

    async def test_simultaneous_directories_and_stale_socket(self) -> None:
        def ssh(*, command: str) -> list[str]:
            return ["sh", "-c", 'test -z "${ATOWM_TOKEN+x}" && ' + command]

        with (
            tempfile.TemporaryDirectory(dir="/tmp") as root,
            patch.dict(os.environ, HOME=root, CODEX_HOME=root + "/.codex", ATOWM_TOKEN="private"),
            patch.object(Target, "ssh_args", side_effect=ssh),
        ):
            home = Path(root) / ".codex"
            settings = home / "app-server-daemon/settings.json"
            settings.parent.mkdir(parents=True)
            settings.write_text('{"shutdownGraceSeconds":0,"updater":{"autoUpdateEnabled":false}}')
            endpoint = home / "app-server-control/app-server-control.sock"
            endpoint.parent.mkdir(mode=0o700)
            with socket.socket(socket.AF_UNIX) as stale:
                stale.bind(str(endpoint))

            async def launch(name: str) -> str:
                folder = Path(root) / name
                folder.mkdir()
                async with tunnel(Target("test", None, str(folder))) as (cwd, stream):
                    self.assertEqual(cwd, str(folder))

                    async def connected(ui: Connection) -> None:
                        await relay(ui, stream, Mock())

                    path = str(folder / "local")
                    async with await unix_serve(connected, path), unix_connect(path) as client:
                        await rpc(client, 1, "initialize", clientInfo=dict(name="test", version="1"))
                        await client.send('{"method":"initialized"}')
                        result = await rpc(client, 2, "thread/start", cwd=cwd, ephemeral=True)
                        self.assertEqual(result["cwd"], cwd)
                        return result["thread"]["id"]

            daemon = ["codex", "app-server", "daemon"]
            try:
                a, b = await asyncio.gather(launch("one"), launch("two 'quoted' $HOME"))
                self.assertNotEqual(a, b)
                listener = endpoint.stat()
                self.assertNotIn(await launch("third"), (a, b))
                self.assertEqual(endpoint.stat().st_ino, listener.st_ino)
                status = json.loads(subprocess.check_output([*daemon, "start"]))
                self.assertEqual(status["status"], "alreadyRunning")
                self.assertEqual(status["socketPath"], str(endpoint))
                async with tunnel(Target("test", None, "")) as (cwd, _):
                    self.assertEqual(cwd, root)
                with self.assertRaises(OSError):
                    async with tunnel(Target("test", None, root + "/missing")):
                        self.fail("missing directory accepted")
            finally:
                subprocess.run([*daemon, "stop"], check=True)
