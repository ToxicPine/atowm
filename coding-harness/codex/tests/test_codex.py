import asyncio
import json
import os
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from atowm_codex.client import tunnel
from atowm_codex.hooks import ConnectionState, Hooks, PendingTurn
from atowm_harness.activity import Activity
from atowm_viewer import Target
from websockets.asyncio.client import unix_connect


class Codex(unittest.IsolatedAsyncioTestCase):
    def test_only_this_clients_saved_turn_controls_the_workspace(self) -> None:
        send = Mock()
        hooks = Hooks(send)
        source = ConnectionState()
        session = str(uuid4())
        for extra in ({"ephemeral": True}, {"parentThreadId": session}, {}):
            thread = dict(id=str(uuid4()), ephemeral=False) | extra
            if not extra:
                thread["id"] = session
            hooks.observe(source, False, json.dumps(dict(result=dict(thread=thread))))
            params = dict(threadId=thread["id"], input=[dict(text="Test")])
            hooks.observe(source, True, json.dumps(dict(id=1, method="turn/start", params=params)))
            hooks.observe(source, False, '{"id":1,"result":{"turn":{"id":"turn"}}}')
            rename = dict(threadId=thread["id"], threadName="Review")
            hooks.observe(source, False, json.dumps(dict(method="thread/name/updated", params=rename)))
        for ident in (str(uuid4()), session):
            params = dict(threadId=ident, turnId="turn")
            hooks.observe(
                source, False, json.dumps(dict(id=3, method="item/tool/requestUserInput", params=params))
            )
            done = dict(threadId=ident, turn=dict(id="turn", status="failed"))
            hooks.observe(source, False, json.dumps(dict(method="turn/completed", params=done)))
        self.assertEqual(
            [c.args[0] for c in send.call_args_list],
            [
                Activity("working"),
                Activity("working"),
                Activity("working", "Codex needs your input."),
                Activity("failed"),
            ],
        )
        self.assertEqual(send.call_args.args[1], "Review")
        self.assertEqual(send.call_args.args[2][-1], session)

    def test_reconnect_reconciles_only_the_locally_started_turn(self) -> None:
        hooks = Hooks(Mock())
        first, second = ConnectionState(), ConnectionState()
        session = str(uuid4())
        thread = dict(id=session, ephemeral=False)
        hooks.reply(first, dict(result=dict(thread=thread)))
        hooks.request(first, dict(id=1, method="turn/start", params=dict(threadId=session, input=[])))
        accepted = dict(id=1, result=dict(turn=dict(id="mine")))
        hooks.reply(second, accepted)
        self.assertEqual(hooks.activity, Activity("idle"))
        hooks.reply(first, accepted)
        hooks.disconnected(first)
        self.assertEqual(hooks.activity, Activity("working"))

        hooks.request(second, dict(id=1, method="thread/resume"))
        active = dict(type="active", activeFlags=["waitingOnApproval"])
        resumed = dict(thread, status=active, turns=[dict(id="other", status="completed")])
        hooks.reply(second, dict(id=1, result=dict(thread=resumed)))
        done = dict(id="mine", status="completed")
        # A late event on the old connection must not clear the resumed request.
        hooks.event(first, dict(method="turn/completed", params=dict(threadId=session, turn=done)))
        self.assertEqual(hooks.activity, Activity("working", "Codex needs your input."))
        hooks.request(second, dict(id=2, method="thread/turns/list", params=dict(threadId=session)))
        hooks.reply(second, dict(id=2, result=dict(data=[done])))
        self.assertEqual(hooks.activity, Activity("complete"))

    def test_staged_turn_waits_for_loaded_tui_and_never_replays(self) -> None:
        session = str(uuid4())
        hooks = Hooks(Mock(), PendingTurn(session, []))

        def attach(thread: str) -> ConnectionState:
            source = ConnectionState()
            hooks.request(source, dict(id=1, method="thread/resume"))
            hooks.reply(source, dict(id=1, result=dict(thread=dict(id=thread, ephemeral=False))))
            self.assertIsNone(hooks.start_pending(source))
            hooks.request(source, dict(method="skills/list"))
            return source

        self.assertIsNone(hooks.start_pending(attach(str(uuid4()))))
        source = attach(session)
        start = json.loads(hooks.start_pending(source) or "{}")
        self.assertEqual(start["params"], dict(threadId=session, input=[]))
        # The connection drops after sending the request, before any response.
        hooks.disconnected(source)
        self.assertIsNone(hooks.start_pending(attach(session)))

    async def test_shared_daemon(self) -> None:
        # Substitute a shell for SSH. Use real Codex startup, proxy and thread creation.
        def ssh(*, command: str) -> list[str]:
            return ["sh", "-c", 'test -z "${ATOWM_TOKEN+x}" && ' + command]

        async def launch(host: Target | None) -> str:
            async with (
                tunnel(host) as (cwd, stream),
                unix_connect(sock=stream, close_timeout=1) as client,
            ):
                self.assertEqual(cwd, host.path if host else os.getcwd())
                await client.send(
                    '{"id":1,"method":"initialize","params":{"clientInfo":{"name":"test","version":"1"}}}'
                )
                await client.recv()
                await client.send('{"method":"initialized"}')
                params = dict(cwd=cwd, ephemeral=True)
                await client.send(json.dumps(dict(id=2, method="thread/start", params=params)))
                while (reply := json.loads(await client.recv())).get("id") != 2:
                    pass
                self.assertNotIn("error", reply)
                self.assertEqual(reply["result"]["cwd"], cwd)
                return reply["result"]["thread"]["id"]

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
            folder = Path(root).resolve() / "two 'quoted' $HOME"
            folder.mkdir()
            try:
                async with asyncio.timeout(30):
                    a, b = await asyncio.gather(launch(None), launch(Target("dev", None, str(folder))))
                    self.assertNotEqual(a, b)
                    listener = endpoint.stat().st_ino
                    self.assertNotIn(await launch(None), (a, b))
                    self.assertEqual(endpoint.stat().st_ino, listener)
            finally:
                subprocess.run(["codex", "app-server", "daemon", "stop"], check=True)
