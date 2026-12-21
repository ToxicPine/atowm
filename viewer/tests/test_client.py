import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from atowm_viewer import Target
from atowm_viewer.client import attach, discover

SESSION = "a" * 32


class Client(unittest.TestCase):
    def test_destination(self) -> None:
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
        self.assertEqual(target.ssh()[-3:], ["--", "me@DevBox", "atowm-remote"])
        self.assertEqual(Target.parse("ssh://[::1]").destination, "::1")
        self.assertEqual(Target.parse("ssh://lab/a%20b%23").path, "/a b#")
        self.assertEqual(Target.parse("ssh://lab").environment()["ATOWM_SSH_PORT"], "")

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

    def test_ordinary_login_and_project_directory_need_no_remote_helper(self) -> None:
        self.assertEqual(Target.parse("ssh://me@lab").terminal(), ["ssh", "-t", "--", "me@lab"])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder).resolve() / "space ' $(false) é"
            path.mkdir()
            shell = path.parent / "login"
            shell.write_text(f"#!{sys.executable}\nimport os, sys\nprint(sys.argv[1], os.getcwd())\n")
            shell.chmod(0o700)
            target = Target.parse(f"ssh://lab{path}")
            command = target.terminal()[-1]
            self.assertNotIn("atowm-remote", command)
            result = subprocess.check_output(
                ["sh", "-c", command], env={**os.environ, "SHELL": str(shell)}, text=True
            )
            self.assertEqual(result.strip(), f"-l {path}")

    def test_only_data_goes_over_stdin(self) -> None:
        target = Target.parse("ssh://box/dir with ' $(touch x)")
        self.assertNotIn(target.path, target.terminal()[-1])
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
