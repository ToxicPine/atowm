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
from atowm_codex.hooks import ConnectionState, Hooks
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
            for acquired in (None, "owner"):
                send.return_value = acquired
                hooks.observe(source, True, json.dumps(dict(id=1, method="turn/start", params=params)))
                hooks.observe(source, False, '{"id":1,"result":{"turn":{"id":"turn"}}}')
                if not acquired:
                    rename = dict(threadId=thread["id"], threadName="Review")
                    hooks.observe(
                        source, False, json.dumps(dict(method="thread/name/updated", params=rename))
                    )
        for ident in (str(uuid4()), session):
            params = dict(threadId=ident, turnId="turn")
            hooks.observe(
                source, False, json.dumps(dict(id=3, method="item/tool/requestUserInput", params=params))
            )
            done = dict(threadId=ident, turn=dict(id="turn", status="failed"))
            hooks.observe(source, False, json.dumps(dict(method="turn/completed", params=done)))
        self.assertEqual(
            [c.args[0] for c in send.call_args_list],
            ["share", "share", "title", "remember", "share", "share"],
        )
        self.assertEqual(send.call_args_list[2].kwargs["value"], "Review")
        self.assertEqual(send.call_args_list[3].kwargs["command"][-1], session)

        self.assertEqual(send.call_args_list[-2].kwargs["value"], "Codex needs your input.")
        send.assert_called_with("share", state="failed", value="")

    def test_reconnect_reconciles_only_the_locally_started_turn(self) -> None:
        send = Mock(return_value="member")
        hooks = Hooks(send)
        first, second, auxiliary = ConnectionState(), ConnectionState(), ConnectionState()
        session = str(uuid4())
        thread = dict(id=session, ephemeral=False)
        hooks.observe(first, False, json.dumps(dict(result=dict(thread=thread))))
        start = dict(id=1, method="turn/start", params=dict(threadId=session, input=[]))
        hooks.observe(first, True, json.dumps(start))
        accepted = '{"id":1,"result":{"turn":{"id":"mine"}}}'
        hooks.observe(auxiliary, False, accepted)
        send.assert_not_called()
        hooks.observe(first, False, accepted)
        send.assert_called_once_with("share", state="working", value="")
        request = dict(
            id=3, method="item/tool/requestUserInput", params=dict(threadId=session, turnId="mine")
        )
        hooks.observe(first, False, json.dumps(request))
        hooks.disconnected(first)
        hooks.disconnected(auxiliary)
        self.assertEqual(send.call_count, 2)
        hooks.observe(second, True, '{"id":1,"method":"thread/resume"}')
        active = dict(type="active", activeFlags=["waitingOnApproval"])
        resumed = dict(thread=dict(thread, status=active, turns=[dict(id="other", status="completed")]))
        hooks.observe(second, False, json.dumps(dict(id=1, result=resumed)))
        send.assert_called_with("share", state="working", value="Codex needs your input.")
        done = dict(id="mine", status="completed")
        # A late event on the old transport must not clear the resumed request.
        event = dict(method="turn/completed", params=dict(threadId=session, turn=done))
        hooks.observe(first, False, json.dumps(event))
        self.assertEqual(send.call_count, 3)
        resolved = dict(method="serverRequest/resolved", params=dict(threadId=session, requestId=3))
        hooks.observe(second, False, json.dumps(resolved))
        send.assert_called_with("share", state="working", value="")
        active["activeFlags"] = []
        status = dict(method="thread/status/changed", params=dict(threadId=session, status=active))
        hooks.observe(second, False, json.dumps(status))
        send.assert_called_with("share", state="working", value="")
        page = dict(id=2, method="thread/turns/list", params=dict(threadId=session))
        hooks.observe(second, True, json.dumps(page))
        hooks.observe(second, False, json.dumps(dict(id=2, result=dict(data=[done]))))
        send.assert_called_with("share", state="complete", value="")
        hooks.finish()
        self.assertEqual(send.call_count, 6)

        # Reconnect after the missed completion is already in the resume snapshot.
        hooks.observe(second, True, json.dumps(start))
        hooks.observe(second, False, accepted)
        hooks.disconnected(second)
        hooks.observe(auxiliary, True, '{"id":1,"method":"thread/resume"}')
        history = dict(thread=dict(thread, turns=[dict(id="mine", status="interrupted")]))
        hooks.observe(auxiliary, False, json.dumps(dict(id=1, result=history)))
        send.assert_called_with("share", state="stopped", value="")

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
            folder = Path(root) / "two 'quoted' $HOME"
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
