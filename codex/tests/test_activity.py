import asyncio
import json
import os
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

from atowm_codex.activity import Activity, Reporter, aggregate
from atowm_codex.opencode import update


async def until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.01)


class Sharing(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        folder = self.enterContext(tempfile.TemporaryDirectory(dir="/tmp"))
        self.enterContext(
            patch.dict(os.environ, ATOWM_SOCKET=folder + "/broker", ATOWM_TASK="workspace")
        )
        self.path = Path(folder) / "agents-workspace"
        self.reports: list[dict[str, object]] = []
        self.locked = False

        def request(data: dict[str, object], *, timeout: int) -> None:
            if data["op"] == "status" and not self.locked:
                raise ValueError("Controller lock required")
            if data["op"] == "lock":
                if self.locked:
                    raise ValueError("Already held")
                self.locked = True
            if data["op"] == "unlock":
                self.locked = False
            self.reports.append(data)

        self.enterContext(patch("atowm_codex.activity.request", request))

    def test_outcomes_and_remote_command_boundary(self) -> None:
        self.assertEqual(aggregate([Activity("complete"), Activity("failed")]), Activity("failed"))
        reporter = Reporter()
        data = dict(session="ses_valid", title="Review", state="working", approval=True)
        update(reporter, json.dumps(dict(data, command=["bad"])).encode(), remote=True)
        self.assertEqual(reporter.command[2:], ["atowm-opencode", "--session", "ses_valid"])
        for bad in (dict(state="close"), dict(session="--exec"), dict(approval="yes")):
            with self.assertRaises(ValueError):
                update(reporter, json.dumps(data | bad).encode(), remote=True)

    async def test_single_controller_and_takeover(self) -> None:
        async with Reporter() as second:
            async with Reporter() as first:
                first.update(Activity("working", "A"), "First", ["first"])
                await until(lambda: self.path.exists() and len(self.reports) >= 5)
                second.update(Activity("working", "B"), "Second", ["second"])
                await until(lambda: len(first.peers) == 1)
                first.update(Activity("complete"), "First", ["first"])
                await until(lambda: {"op": "attention", "value": "B"} in self.reports)
                self.assertEqual(self.reports.count({"op": "working"}), 1)
                self.assertNotIn({"op": "complete"}, self.reports)
                self.assertNotIn({"op": "title", "value": "Second"}, self.reports)
                self.assertEqual(self.reports.count({"op": "lock"}), 1)
            await until(lambda: {"op": "title", "value": "Second"} in self.reports)
            self.assertEqual(self.reports.count({"op": "lock"}), 2)
            self.assertTrue(self.locked)
            second.update(Activity("complete"), "Second", ["second"])
            await until(lambda: self.reports[-1]["op"] == "ack")
            self.assertEqual(self.reports[-2]["op"], "complete")
        self.assertFalse(self.locked)
        self.assertFalse(self.path.exists())

    async def test_peer_exit_and_existing_terminal_lock(self) -> None:
        self.locked = True
        async with Reporter() as first:
            first.update(Activity("complete"), "First", ["first"])
            await until(self.path.exists)
            async with Reporter() as second:
                second.update(Activity("working", "Wait"), "Other", ["other"])
                await until(lambda: {"op": "attention", "value": "Wait"} in self.reports)
            await until(lambda: self.reports[-1]["op"] == "ack")
            self.assertEqual(self.reports[-2]["op"], "complete")
        self.assertTrue(self.locked)
        self.assertNotIn({"op": "unlock"}, self.reports)

    async def test_external_lock_keeps_reporting_passive(self) -> None:
        with patch("atowm_codex.activity.request", side_effect=ValueError("busy")) as request:
            async with Reporter() as agent:
                agent.update(Activity("working"), "Test", ["test"])
                await until(lambda: request.call_count >= 2)
                self.assertFalse(self.path.exists())
            self.assertEqual([c.args[0]["op"] for c in request.call_args_list], ["status", "lock"])
