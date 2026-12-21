import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from atowm.model import Catalogue, Launch, Task
from atowm.remote import Target
from atowm.remote.client import attach, discover
from atowm.remote.server import application, catalogue, handle

SESSION = "a" * 32


class Remote(unittest.TestCase):
    def test_destination_and_persistence(self) -> None:
        uri = "ssh://me@DevBox:2222/work/space here"
        target = Target.parse(uri)
        self.assertEqual(
            target.environment(),
            {
                "ATOWM_SSH_DESTINATION": "me@DevBox",
                "ATOWM_SSH_PORT": "2222",
                "ATOWM_REMOTE_PATH": "/work/space here",
            },
        )
        self.assertEqual(target.ssh()[-3:], ["--", "me@DevBox", "atowm remote"])
        self.assertEqual(Target.parse("ssh://[::1]").destination, "::1")
        self.assertEqual(Target.parse("ssh://lab/a%20b%23").path, "/a b#")
        self.assertEqual(Target.parse("ssh://lab").environment()["ATOWM_SSH_PORT"], "")
        with tempfile.TemporaryDirectory() as folder:
            state = Catalogue(Path(folder))
            task = Task("saved", "lab", uri, str(Path.home()), ["kitty"])
            state.add(task, register=True)
            restored = Catalogue(Path(folder)).tasks[0]
            self.assertEqual(restored.remote, target)
            self.assertFalse(restored.is_home)
            self.assertEqual(Launch.from_task(restored).recreate().remote, target)
            self.assertIsNone(state.new_home().remote)

    def test_reject_password_options_and_ambiguous_hosts(self) -> None:
        for invalid in (
            "",
            "-oProxyCommand=x",
            "u@-host",
            "u:p@host",
            "a@b@c",
            "foo bar",
            "host:0",
            "host:65536",
            "host/%00",
            "host?arg",
            "host#tag",
            "foo\nbar",
            "host;echo",
        ):
            with self.subTest(invalid), self.assertRaises(ValueError):
                Target.parse("ssh://" + invalid)

    def test_only_data_goes_over_stdin(self) -> None:
        target = Target.parse("ssh://box/dir with ' $(touch x)")
        terminal = target.ssh(terminal=True)
        self.assertEqual(terminal[-1], "atowm remote --shell-path " + target.path.encode().hex())
        rows = [
            dict(desktop="id", name="App", command="untrusted"),
            dict(desktop="bad", name="Broken", session=".."),
            dict(desktop="bad", name=None),
        ]
        result = subprocess.CompletedProcess([], 0, json.dumps(dict(status="ok", apps=rows)).encode())
        with (
            patch.dict(os.environ, ATOWM_TOKEN="private"),
            patch("subprocess.run", return_value=result) as run,
        ):
            (app,) = discover(target)
        self.assertEqual(app.desktop, "id")
        self.assertNotIn(target.path, " ".join(run.call_args.args[0]))
        self.assertNotIn("ATOWM_TOKEN", run.call_args.kwargs["env"])
        self.assertEqual(json.loads(run.call_args.kwargs["input"]), dict(op="list", path=target.path))

    def test_only_confirmed_end_is_terminal_and_vnc_greeting_survives(self) -> None:
        target = Target.parse("ssh://box")

        def helper(reply: bytes) -> list[str]:
            return [
                sys.executable,
                "-c",
                f"import sys; sys.stdin.readline(); sys.stdout.buffer.write({reply!r})",
            ]

        for failed in (b"", b'{"error":"offline"}\n', b"banner\n"):
            with (
                patch.object(Target, "ssh", return_value=helper(failed)),
                self.assertRaises((OSError, ValueError)),
            ):
                attach(target, SESSION)
        with patch.object(Target, "ssh", return_value=helper(b'{"status":"gone"}\n')):
            self.assertIsNone(attach(target, SESSION))
        with patch.object(Target, "ssh", return_value=helper(b'{"status":"ready"}\nRFB 003.008\n')):
            tunnel = attach(target, SESSION)
            assert tunnel
            try:
                self.assertEqual(tunnel.stream.recv(12), b"RFB 003.008\n")
            finally:
                tunnel.stop()

    def test_reconnect_is_scoped_to_project_and_close_targets_one_leaf(self) -> None:
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, XDG_RUNTIME_DIR=folder):
            runtime = Path(folder)
            directory = runtime / f"atowm-vnc-{SESSION}"
            with self.assertRaises(ValueError):
                handle(dict(op="close", session="../other"))
            self.assertEqual(handle(dict(op="attach", session=SESSION)), dict(status="gone"))
            directory.mkdir()
            (directory / "app.json").write_text(json.dumps(dict(path="/x", desktop="a", name="A")))
            with patch("atowm.remote.server.installed", return_value=[]) as installed:
                self.assertFalse(catalogue(runtime, "/elsewhere"))
                self.assertEqual(catalogue(runtime, "/x")[0]["session"], SESSION)
                with self.assertRaises(ValueError):
                    application("a")
                installed.assert_called_with(False)
            tree = dict(nodes=[dict(pid=42, id=2), dict(pid=43, id=3, focused=True)])
            with (
                patch("atowm.session.sway.query", return_value=tree),
                patch("atowm.session.sway.command") as command,
            ):
                handle(dict(op="close", session=SESSION))
                command.assert_called_once_with("[con_id=3] kill")
