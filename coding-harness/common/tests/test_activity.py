"""Exercise agent ownership and recovery against the real workspace broker."""

import asyncio
import json
import os
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from atowm.model import Task
from atowm.scopes.control import Control
from atowm_harness.activity import Reporter
from atowm_harness.plugins import Forwarder, PluginSession
from atowm_harness.reports import CLAUDE, OPENCODE, remote_reports


class Sharing(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        root = self.enterContext(tempfile.TemporaryDirectory(dir="/tmp"))
        self.task = Task("workspace", "Test", root, root, [])
        self.ui = Mock()
        self.ui.change.side_effect = Task.update
        self.broker = Control(Path(root) / "broker", self.ui, lambda callback: callback())
        self.broker.start()
        self.addCleanup(self.broker.close)
        self.grants = {
            name: self.broker.grant(self.task) | {"ATOWM_OPENCODE_WINDOW": uuid4().hex} for name in "ABC"
        }
        self.root = Path(root)
        self.windows: dict[str, asyncio.subprocess.Process] = {}

    def token(self, name: str) -> str:
        return self.grants[name]["ATOWM_TOKEN"]

    async def start(self, name: str, state: str = "working", *, approval: bool = False) -> None:
        self.windows[name] = await asyncio.create_subprocess_exec(
            sys.executable,
            # Keep each reporter in a separate process, with a shorter fallback
            # poll for lock handoffs that produce no new activity event.
            "-c",
            "import asyncio\nfrom atowm_harness import activity, reports\n"
            "activity.RECHECK = 0.1\nasyncio.run(reports.local_reports())",
            env=os.environ | self.grants[name],
            stdin=asyncio.subprocess.PIPE,
        )
        self.addAsyncCleanup(self.close_window, name)
        self.send(name, state, approval=approval)

    def send(self, name: str, state: str, *, approval: bool = False) -> None:
        stream = self.windows[name].stdin
        assert stream
        report = dict(session="ses_main", title=name, state=state, approval=approval)
        stream.write(json.dumps(report).encode() + b"\n")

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

    async def expect(self, state: str, *, approval: bool = False, owner: str | None = None) -> None:
        for _ in range(700):
            actual = "working" if self.task.working else self.task.run
            owns = owner is None or self.broker.owners.get(self.task.id) == self.token(owner)
            if owns and actual == state and bool(self.task.attention) == approval:
                return
            await asyncio.sleep(0.01)
        self.fail(f"Expected {state=}, {approval=}, {owner=}. Got {self.task.snapshot()}")

    async def test_attention_and_work_survive_handoff(self) -> None:
        await self.start("A")
        await self.expect("working", owner="A")
        timer = self.task.run
        await self.start("B", approval=True)
        await self.expect("working", approval=True, owner="A")
        await self.start("C")
        async with asyncio.timeout(5):
            while len(list(self.root.glob("agents-workspace/*.json"))) != 3:
                await asyncio.sleep(0.01)
        self.assertIs(self.task.run, timer)
        self.assertEqual(self.task.title, "A")
        self.send("A", "complete")
        await self.close_window("A")
        await self.expect("working", approval=True)
        self.assertIn(self.broker.owners[self.task.id], {self.token("B"), self.token("C")})
        self.send("B", "complete")
        await self.expect("working")
        self.send("C", "complete")
        await self.expect("complete")

    async def test_foreign_lock_release_without_another_event(self) -> None:
        self.broker.lock(self.task, self.token("C"))
        await self.start("A", approval=True)
        async with asyncio.timeout(5):
            while not list(self.root.glob("agents-workspace/*.json")):
                await asyncio.sleep(0.01)
        self.assertEqual(self.broker.owners[self.task.id], self.token("C"))
        self.broker.unlock(self.task)
        await self.expect("working", approval=True, owner="A")

    async def test_unlock_during_publish_yields_to_another_window(self) -> None:
        def unlock_on_working(task: Task, action: str, value: str = "") -> None:
            task.update(action, value)
            if action == "working":
                # Revoke the grant between the working and ack operations.
                self.ui.change.side_effect = Task.update
                self.broker.unlock(task)

        self.ui.change.side_effect = unlock_on_working
        await self.start("A")
        await self.expect("stopped")
        await self.start("B", "complete")
        await self.expect("working", owner="B")

    async def test_completion_during_helper_restart_replaces_the_interrupted_turn(self) -> None:
        await self.start("A", "complete")
        await self.expect("complete", owner="A")
        await self.start("B", approval=True)
        await self.expect("working", approval=True, owner="A")
        await self.close_window("B", kill=True)
        await self.expect("stopped", owner="A")
        window = self.grants["B"]["ATOWM_OPENCODE_WINDOW"]
        (self.root / "agents-workspace" / f"{window}.tmp").write_bytes(b"{")
        await self.start("B", "complete")
        await self.expect("complete", owner="A")

    async def test_controller_crash_and_terminal_exit(self) -> None:
        await self.start("A")
        await self.expect("working", owner="A")
        await self.start("B", approval=True)
        await self.expect("working", approval=True, owner="A")
        await self.close_window("A", kill=True)
        self.broker.ended(self.task, self.token("A"))
        await self.expect("working", approval=True, owner="B")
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
            await self.start("A", "complete")
            await self.expect("complete", owner="A")
            await self.close_window("A")
            self.assertEqual(self.broker.owners.get(self.task.id), self.token("A") if manual else None)

    async def test_forwarded_hook_finishes_while_disconnected(self) -> None:
        # zmx keeps the original address. Reattachment replaces its symlink.
        path = self.root / "reports"
        link = self.root / "forward"
        link.symlink_to(path)
        listener = self.enterContext(socket.socket(socket.AF_UNIX))
        listener.bind(str(path))
        listener.listen()
        self.enterContext(patch.dict(os.environ, self.grants["A"]))
        stop = threading.Event()
        server = asyncio.create_task(remote_reports(CLAUDE, listener, stop))
        forwarder = Forwarder(str(link))
        session = str(uuid4())
        window = PluginSession(CLAUDE, Reporter(), forwarder)
        try:
            window.event(session, "start", "Review")
            window.event(session, "waiting")
            await self.expect("working", approval=True)
            link.unlink()
            window.event(session, "complete")
            await asyncio.sleep(0.1)
            link.symlink_to(path)
            await self.expect("complete")
            self.assertEqual(self.ui.catalogue.remember.call_count, 1)
            launch = self.ui.catalogue.remember.call_args.args[0]
            self.assertEqual(launch.command, ["kitty", "--", "atowm-claude", "--resume", session])
        finally:
            stop.set()
            await server

    async def test_remote_approval_expires_and_recovers(self) -> None:
        path = str(self.root / "reports")
        listener = self.enterContext(socket.socket(socket.AF_UNIX))
        listener.bind(path)
        listener.listen()
        stop = threading.Event()
        self.enterContext(patch.dict(os.environ, self.grants["A"]))
        self.enterContext(patch("atowm_harness.reports.REPORT_TIMEOUT", 0.5))
        server = asyncio.create_task(remote_reports(OPENCODE, listener, stop))

        async def report(session: str) -> bytes:
            reader, writer = await asyncio.open_unix_connection(path)
            data = dict(session=session, title="Review", state="working", approval=True, command=["bad"])
            writer.write(json.dumps(data).encode() + b"\n")
            try:
                return await asyncio.wait_for(reader.readline(), 2)
            finally:
                writer.close()
                await writer.wait_closed()

        try:
            self.assertEqual(await report("--exec"), b"")
            self.assertEqual(await report("ses_main"), b"ok\n")
            await self.expect("working", approval=True)
            await self.expect("stopped")
            # The remote peer can select a session, never a local command.
            launch = self.ui.catalogue.remember.call_args.args[0]
            self.assertEqual(launch.command[2:], ["atowm-opencode", "--session", "ses_main"])
            self.assertEqual(await report("ses_main"), b"ok\n")
            await self.expect("working", approval=True)
        finally:
            stop.set()
            await server
