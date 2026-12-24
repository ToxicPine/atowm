"""Drive both commands through a real workspace socket."""

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from atowm_common.protocol import NotPlaced, OutcomeUnknown
from atowm_tools.cli import main as hook
from atowm_tools.desktop import cli
from broker import Broker


class Controller(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.broker = self.enterContext(Broker(self.root))
        self.enterContext(patch.dict(os.environ, self.broker.grant()))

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

    def test_reports_need_the_lock_and_keep_their_text(self) -> None:
        self.assertIn("lock required", json.loads(self.invoke("atowm", "status", code=1))["error"])
        self.invoke("atowmctl", "lock")
        self.assertEqual(self.invoke("atowm", "title", "--", "--Review café"), "Active\n")
        self.invoke("atowmctl", "working")
        self.invoke("atowmctl", "attention", "--", "-Continue?\nPlease confirm")
        self.assertEqual(json.loads(self.invoke("atowm", "status")), self.broker.status())
        self.assertEqual(self.broker.title, "--Review café")
        self.assertEqual(self.broker.attention, "-Continue?\nPlease confirm")

    def test_remember_sends_literal_argv_and_the_caller_directory(self) -> None:
        command = ["--", "--help", "two words", "", "a; $PATH"]
        for name, options, directory in (
            ("atowmctl", [], os.getcwd()),
            ("atowm", ["--cwd", str(self.root)], str(self.root.resolve())),
        ):
            with self.subTest(name=name):
                self.invoke(name, "lock")
                self.invoke(name, "remember", "--title", "Resume me", *options, "--", *command)
                self.assertEqual(
                    self.broker.requests[-1],
                    dict(op="remember", title="Resume me", cwd=directory, command=command),
                )

    def test_usage_and_ambiguous_failures_never_repeat_an_edit(self) -> None:
        self.invoke("atowmctl", "lock")

        def lose(_: str) -> None:
            raise OutcomeUnknown("Lost\nreply")

        self.broker.reported = lose
        for name in ("atowm", "atowmctl"):
            with self.subTest(name=name):
                self.broker.requests.clear()
                error = self.invoke(name, "remember", "--cwd", code=2)
                self.assertIn("--cwd", json.loads(error)["error"])
                self.assertFalse(self.broker.requests)
                error = self.invoke(name, "title", "New", code=1)
                self.assertEqual(json.loads(error), {"error": "Lost\nreply", "outcome": "unknown"})
                self.assertEqual(len(self.broker.requests), 1)

        def refuse(_: object) -> None:
            raise NotPlaced("No target")

        self.broker.window = refuse
        error = self.invoke("atowm", "tab", "--anchor", "42", "--", "kitty", code=1)
        self.assertEqual(json.loads(error), {"error": "No target", "outcome": "not_placed"})

    def test_forwarded_commands_keep_separators_and_empty_arguments(self) -> None:
        self.invoke("atowmctl", "lock")
        for prefix in (("tab",), ("split", "horizontal")):
            for command in (["kitty", "--", "two words", ""], ["--", "--help"]):
                with self.subTest(prefix=prefix, command=command):
                    self.assertEqual(self.invoke("atowm", *prefix, "--", *command), "")
                    self.assertEqual(self.broker.requests[-1]["command"], command)

    def test_close_options_and_status_output(self) -> None:
        for args in (("begin", "--force"), ("finish", "--wait", "3"), ("status", "--wait", "21")):
            usage = self.invoke("atowm", "close", *args, code=2)
            self.assertIn(args[1], json.loads(usage)["error"])
        self.assertFalse(self.broker.requests)

        self.invoke("atowmctl", "lock")
        self.assertEqual(self.invoke("atowm", "close"), "")
        self.assertEqual(self.broker.requests[-1], dict(op="close"))
        self.broker.window = lambda _: {"state": "closing", "ready": False}
        line = self.invoke("atowm", "close", "status", "--wait", "5")
        self.assertEqual(line, '{"state":"closing","ready":false}\n')
        self.assertEqual(self.broker.requests[-1], dict(op="close", action="status", wait=5))
