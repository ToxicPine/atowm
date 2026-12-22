"""Drive both CLI entry points through a real workspace socket."""

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from atowm.__main__ import cli
from atowm.model import Catalogue, Task
from atowm.scopes.control import Control
from atowm_common.protocol import NotPlaced, OutcomeUnknown
from atowm_tools.cli import main as hook


class Controller(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.task = Task("t", "Demo", "", str(self.root), ["kitty"])
        self.shell = Mock(catalogue=Catalogue(self.root))
        self.shell.change.side_effect = Task.update
        self.shell.activity.worktrees.branch.return_value = ""
        self.broker = Control(self.root / "sock", self.shell, lambda f: f())
        self.broker.start()
        self.addCleanup(self.broker.close)
        self.enterContext(patch.dict(os.environ, self.broker.grant(self.task)))

    def invoke(self, name: str, *args: str, code: int = 0) -> str:
        with (
            patch.object(sys, "argv", [name, *args]),
            redirect_stdout(io.StringIO()) as out,
            redirect_stderr(io.StringIO()) as err,
        ):
            try:
                (cli if name == "atowm" else hook)()
            except SystemExit as exit:
                self.assertEqual(exit.code, code, args)
            else:
                self.assertEqual(code, 0, args)
        if code:
            self.assertEqual(out.getvalue(), "", args)
            output = err.getvalue()
        else:
            self.assertEqual(err.getvalue(), "", args)
            output = out.getvalue()
            if name == "atowmctl":
                self.assertEqual(output, "", args)
        if code or args[0] == "status":
            self.assertTrue(output.endswith("\n"), args)
            self.assertEqual(len(output.splitlines()), 1, args)
        return output

    def test_hooks_update_live_status_until_the_grant_is_revoked(self) -> None:
        self.assertIn("lock required", json.loads(self.invoke("atowm", "status", code=1))["error"])
        self.invoke("atowmctl", "lock")
        self.assertEqual(self.invoke("atowm", "title", "--", "--Review café"), "Active\n")
        with patch("atowm.model.time.time", return_value=1700000000.75):
            self.invoke("atowmctl", "working")
        self.invoke("atowmctl", "attention", "--", "-Continue?\nPlease confirm")
        expected = {
            "title": "--Review café",
            "pinned": False,
            "snoozed": False,
            "state": {"kind": "working", "started_at": 1700000000},
            "attention": "-Continue?\nPlease confirm",
        }
        self.assertEqual(json.loads(self.invoke("atowm", "status")), expected)
        self.invoke("atowmctl", "complete")
        expected["state"] = {"kind": "complete"}
        self.assertEqual(json.loads(self.invoke("atowm", "status")), expected)
        self.invoke("atowmctl", "ack")
        del expected["attention"]
        self.assertEqual(json.loads(self.invoke("atowm", "status")), expected)
        self.broker.forget(self.task)
        self.assertIn("expired", json.loads(self.invoke("atowmctl", "lock", code=1))["error"])

    def test_remember_survives_restart_with_literal_argv_and_caller_directory(self) -> None:
        command = ["--", "--help", "two words", "", "a; $PATH"]
        with patch.dict(os.environ, ATOWM_REMOTE_PATH="/work"):
            for name, options, directory in (
                ("atowmctl", [], os.getcwd()),
                ("atowm", ["--cwd", str(self.root)], str(self.root.resolve())),
            ):
                with self.subTest(name=name):
                    self.assertEqual(self.invoke(name, "lock"), "")
                    args = ("remember", "--title", "Resume me", *options, "--", *command)
                    self.assertEqual(self.invoke(name, *args), "")
                    (saved,) = Catalogue(self.root).history
                    self.assertEqual(
                        (saved.title, saved.cwd, saved.command), ("Resume me", directory, command)
                    )
                    self.assertEqual(self.invoke(name, "unlock"), "")

    def test_usage_and_ambiguous_failures_never_repeat_an_edit(self) -> None:
        self.invoke("atowmctl", "lock")
        self.shell.change.side_effect = OutcomeUnknown("Lost\nreply")
        for name in ("atowm", "atowmctl"):
            with self.subTest(name=name):
                error = self.invoke(name, "remember", "--cwd", code=2)
                self.assertIn("--cwd", json.loads(error)["error"])
                self.assertFalse(self.shell.catalogue.history)
                error = self.invoke(name, "refresh-apps", code=1)
                self.assertIn("local", json.loads(error)["error"])
                error = self.invoke(name, "title", "New", code=1)
                self.assertEqual(json.loads(error), {"error": "Lost\nreply", "outcome": "unknown"})
                self.shell.change.assert_called_once()
                self.shell.change.reset_mock()
        self.shell.window_request.side_effect = NotPlaced("No target")
        error = self.invoke("atowm", "tab", "--anchor", "42", "--", "kitty", code=1)
        self.assertEqual(json.loads(error), {"error": "No target", "outcome": "not_placed"})
        self.shell.window_request.assert_called_once()

    def test_forwarded_commands_keep_separators_and_empty_arguments(self) -> None:
        self.invoke("atowmctl", "lock")
        self.shell.window_request.return_value = None
        for prefix in (("tab",), ("split", "horizontal")):
            for command in (["kitty", "--", "two words", ""], ["--", "--help"]):
                with self.subTest(prefix=prefix, command=command):
                    self.assertEqual(self.invoke("atowm", *prefix, "--", *command), "")
                    self.assertEqual(self.shell.window_request.call_args.args[1]["command"], command)

    def test_workspace_close_modes_require_the_lock_and_keep_plain_close_separate(self) -> None:
        for args in (("begin", "--force"), ("cancel", "--wait", "3"), ("status", "--wait", "21")):
            self.assertIn("error", json.loads(self.invoke("atowm", "close", *args, code=2)))
        denied = self.invoke("atowm", "close", "finish", "--force", code=1)
        self.assertIn("lock required", json.loads(denied)["error"])
        self.shell.window_request.assert_not_called()
        self.shell.close_workspace.assert_not_called()

        self.invoke("atowmctl", "lock")
        self.assertEqual(self.invoke("atowm", "close"), "")
        self.shell.close_workspace.assert_called_once_with(self.task)
        status = {"state": "closing", "ready": False, "remaining": [], "pending": [{"pid": 123, "app": "vim"}]}
        self.shell.window_request.return_value = status
        line = self.invoke("atowm", "close", "status", "--wait", "5")
        self.assertEqual(line, json.dumps(status, separators=(",", ":")) + "\n")
        self.assertEqual(self.shell.window_request.call_args.args[1]["wait"], 5)
        self.shell.window_request.side_effect = OutcomeUnknown("Lost close reply")
        error = self.invoke("atowm", "close", "finish", "--force", code=1)
        self.assertEqual(json.loads(error), {"error": "Lost close reply", "outcome": "unknown"})
        self.assertEqual(self.shell.window_request.call_count, 2)
