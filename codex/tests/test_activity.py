"""Exercise the real controller with a separate process and grant per window."""

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from atowm.model import Task
from atowm.scopes.control import Control
from atowm_codex.activity import Activity, Reporter
from atowm_codex.opencode import update
from atowm_codex.windows import aggregate

AGENT = """
import asyncio, json, sys
from atowm_codex import activity

activity.RECHECK = 0.1

async def run():
    async with activity.Reporter() as reporter:
        while line := await asyncio.to_thread(sys.stdin.readline):
            state, attention, title = json.loads(line)
            reporter.update(activity.Activity(state, attention), title, [title])

asyncio.run(run())
"""


class Sharing(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        root = self.enterContext(tempfile.TemporaryDirectory(dir="/tmp"))
        self.task = Task("workspace", "Test", root, root, [])
        self.ui = Mock()
        self.ui.change.side_effect = Task.update
        self.broker = Control(Path(root) / "broker", self.ui, lambda callback: callback())
        self.broker.start()
        self.addCleanup(self.broker.close)
        self.grants = {key: self.broker.grant(self.task) for key in ("A", "B", "C")}
        self.folder = Path(root) / "agents-workspace"
        self.windows: dict[str, asyncio.subprocess.Process] = {}

    def token(self, key: str) -> str:
        return self.grants[key]["ATOWM_TOKEN"]

    def owner(self) -> str | None:
        return self.broker.owners.get(self.task.id)

    async def launch(self, name: str, *args: str, **env: str) -> None:
        self.windows[name] = await asyncio.create_subprocess_exec(
            sys.executable,
            *args,
            env=os.environ | self.grants[name] | env,
            stdin=asyncio.subprocess.PIPE,
        )
        self.addAsyncCleanup(self.close_window, name)

    async def start(self, name: str, state: str = "working", attention: str = "") -> None:
        await self.launch(name, "-c", AGENT)
        self.send(name, state, attention)

    def send(self, name: str, state: str, attention: str = "") -> None:
        stream = self.windows[name].stdin
        assert stream
        stream.write(json.dumps([state, attention, name]).encode() + b"\n")

    async def close_window(self, name: str, *, kill: bool = False) -> None:
        if not (proc := self.windows.pop(name, None)):
            return
        assert proc.stdin
        if kill:
            proc.kill()
        proc.stdin.close()
        try:
            result = await asyncio.wait_for(proc.wait(), 5)
        except TimeoutError:
            proc.kill()
            await proc.wait()
            raise
        if not kill:
            self.assertEqual(result, 0)

    async def expect(self, state: str, attention: str = "", owner: str | None = None) -> None:
        for _ in range(400):
            actual = "working" if self.task.working else self.task.run
            if (actual, self.task.attention) == (state, attention) and (
                owner is None or self.owner() == self.token(owner)
            ):
                return
            await asyncio.sleep(0.01)
        self.fail(f"Expected {state} {attention} with {owner}, got {self.task.snapshot()}")

    async def test_three_windows_and_handoff(self) -> None:
        await self.start("A", attention="A")
        await self.expect("working", "A", "A")
        timer = self.task.run
        await self.start("B", attention="B")
        await self.start("C")
        async with asyncio.timeout(5):
            while len(list(self.folder.glob("*.json"))) != 3:
                await asyncio.sleep(0.01)
        self.send("A", "complete")
        await self.expect("working", "B", "A")
        self.assertIs(self.task.run, timer)
        self.assertEqual(self.task.title, "A")
        await self.close_window("A")
        await self.expect("working", "B")
        self.assertIn(self.owner(), {self.token("B"), self.token("C")})
        self.send("B", "complete")
        await self.expect("working")
        self.send("C", "complete")
        await self.expect("complete")
        await self.close_window("B")
        await self.close_window("C")
        self.assertIsNone(self.owner())

    async def test_foreign_lock_release_without_another_event(self) -> None:
        self.broker.lock(self.task, self.token("C"))
        await self.start("B", attention="B")
        await self.start("A", "complete")
        async with asyncio.timeout(5):
            while len(list(self.folder.glob("*.json"))) != 2:
                await asyncio.sleep(0.01)
        self.assertEqual(self.owner(), self.token("C"))
        self.broker.unlock(self.task)
        await self.expect("working", "B")
        self.send("B", "complete")
        await self.expect("complete")

    async def test_manual_unlock_transfers_control_with_no_new_activity(self) -> None:
        self.broker.lock(self.task, self.token("A"))
        await self.start("A")
        await self.expect("working", owner="A")
        await self.start("B", attention="B")
        await self.expect("working", "B", "A")
        self.broker.unlock(self.task)
        await self.expect("working", "B", "B")
        self.send("B", "complete")
        await self.expect("working", owner="B")

    async def test_unlock_during_publish_does_not_reclaim_the_grant(self) -> None:
        def unlock_on_working(task: Task, action: str, value: str = "") -> None:
            task.update(action, value)
            if action == "working":
                # Revoke the grant between the working and ack operations.
                self.ui.change.side_effect = Task.update
                self.broker.unlock(task)

        self.ui.change.side_effect = unlock_on_working
        await self.start("A")
        await self.expect("stopped")
        await asyncio.sleep(0.4)
        self.assertIsNone(self.owner())
        await self.start("B", "complete")
        await self.expect("working", owner="B")

    async def test_interrupted_peer_is_not_success(self) -> None:
        await self.start("A", "complete")
        await self.expect("complete", owner="A")
        for kill in (False, True):
            await self.start("B", attention="B")
            await self.expect("working", "B", "A")
            await self.close_window("B", kill=kill)
            await self.expect("stopped", owner="A")
            self.send("A", "working")
            await self.expect("working")
            self.send("A", "complete")
            await self.expect("complete")

    async def test_opencode_finishes_while_its_helper_is_down(self) -> None:
        window = uuid4()

        async def helper(state: str) -> None:
            await self.launch(
                "B", "-m", "atowm_codex.opencode", "--report", ATOWM_OPENCODE_WINDOW=str(window)
            )
            stream = self.windows["B"].stdin
            assert stream
            data = dict(session="ses_main", title="Test", state=state, approval=state == "working")
            stream.write(json.dumps(data).encode() + b"\n")

        await self.start("A", "complete")
        await self.expect("complete", owner="A")
        await helper("working")
        await self.expect("working", "OpenCode needs your approval.", "A")
        await self.close_window("B", kill=True)
        await self.expect("stopped", owner="A")
        # Simulate a crash between opening a staging file and publishing it.
        (self.folder / f"{window.hex}.tmp").write_bytes(b"{")
        await helper("complete")
        await self.expect("complete", owner="A")
        self.assertEqual(len(list(self.folder.glob("*.json"))), 2)
        self.assertEqual(self.task.title, "A")

    async def test_leader_crash_and_delayed_terminal_exit(self) -> None:
        await self.start("A")
        await self.expect("working", owner="A")
        await self.start("B", attention="B")
        await self.expect("working", "B", "A")
        await self.close_window("A", kill=True)
        await asyncio.sleep(0.4)
        self.assertEqual(self.owner(), self.token("A"))
        self.broker.ended(self.task, self.token("A"))
        await self.expect("working", "B", "B")
        self.send("B", "complete")
        await self.expect("stopped")

    async def test_restart_only_releases_an_agent_grant(self) -> None:
        for manual in (False, True):
            await self.start("A")
            await self.expect("working", owner="A")
            await self.close_window("A", kill=True)
            if manual:
                self.broker.unlock(self.task)
                self.broker.lock(self.task, self.token("A"))
            await self.start("A", attention="restarted")
            await self.expect("working", "restarted", "A")
            self.send("A", "complete")
            await self.expect("complete", owner="A")
            await self.close_window("A")
            self.assertEqual(self.owner(), self.token("A") if manual else None)

    async def test_ordinary_ssh_shell_uses_only_the_relay(self) -> None:
        with (
            patch.dict(os.environ, ATOWM_SOCKET="relay", ATOWM_TOKEN="remote", ATOWM_TASK=""),
            patch("atowm_codex.activity.request") as request,
        ):
            async with Reporter() as agent:
                agent.update(Activity("working"), "Test", ["test"])
                async with asyncio.timeout(3):
                    while request.call_count < 5:
                        await asyncio.sleep(0.01)
        self.assertEqual(
            [c.args[0]["op"] for c in request.call_args_list],
            ["lock", "working", "ack", "title", "remember", "lock", "stopped"],
        )

    def test_outcomes_and_remote_command_boundary(self) -> None:
        self.assertEqual(aggregate([Activity("complete"), Activity("failed")]), Activity("failed"))
        reporter = Reporter()
        data = dict(session="ses_valid", title="Review", state="working", approval=True)
        update(reporter, json.dumps(dict(data, command=["bad"])).encode(), remote=True)
        self.assertEqual(reporter.command[2:], ["atowm-opencode", "--session", "ses_valid"])
        for bad in (dict(state="close"), dict(session="--exec"), dict(approval="yes")):
            with self.assertRaises(ValueError):
                update(reporter, json.dumps(data | bad).encode(), remote=True)
