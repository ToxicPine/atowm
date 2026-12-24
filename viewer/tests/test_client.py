import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from atowm_common.projects import DirectoryIssue
from atowm_viewer import Target, ssh_environment, terminal
from atowm_viewer.client import (
    DisplayPending,
    Lookup,
    Rejected,
    RequestError,
    attach,
    close_window,
    request,
    response,
)

SESSION = "a" * 32


class Client(unittest.TestCase):
    def test_workspace_environment(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(Target.from_environment())
            for uri in (
                "ssh://dev",
                "ssh://me@DevBox:2222/work/space here",
                "ssh://me@[::1]:2222/a%20%3F%23%25",
            ):
                target = Target.parse(uri)
                self.assertEqual(Target.parse(target.uri), target)
                os.environ.update(target.environment())
                self.assertEqual(Target.from_environment(), target)
            for field, value in (
                ("ATOWM_SSH_PORT", "0"),
                ("ATOWM_SSH_PORT", "ssh"),
                ("ATOWM_SSH_PORT", "65536"),
                ("ATOWM_SSH_DESTINATION", "-V"),
                ("ATOWM_REMOTE_PATH", "relative"),
                ("ATOWM_REMOTE_PATH", "/bad\n"),
            ):
                with patch.dict(os.environ, {field: value}), self.assertRaises(ValueError):
                    Target.from_environment()

    def test_ssh_modes_keep_their_authentication_and_forwarding_rules(self) -> None:
        target = Target.parse("ssh://user@lab:2200")
        for mode in ("batch", "probe", "interactive"):
            with self.subTest(mode=mode):
                args = target.ssh_args("-M", mode=mode, control="/socket")
                self.assertEqual(args[-2:], ["--", "user@lab"])
                self.assertEqual(args[args.index("-p") + 1], "2200")
                self.assertIn("-oControlPath=/socket", args)
                self.assertIn("-t" if mode == "interactive" else "-T", args)
                for option in ("-a", "-x", "-oBatchMode=yes", "-oClearAllForwardings=yes"):
                    self.assertEqual(option in args, mode == "batch")

    def test_only_a_plain_login_inherits_remote_command(self) -> None:
        target = Target.parse("ssh://lab")
        override = "-oRemoteCommand=none"
        self.assertNotIn(override, terminal.command(target))
        for args in (
            target.ssh(),
            target.ssh_args("-N"),
            target.ssh_args(mode="probe"),
            terminal.command(Target.parse("ssh://lab/project")),
            terminal.command(target, session="atowm-" + "1" * 16),
        ):
            self.assertEqual(args.count(override), 1)
            self.assertLess(args.index(override), args.index("--"))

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

    def test_terminal_names_a_bad_folder_without_a_helper(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder).resolve() / "a ' $(false) é"
            target = Target.parse(f"ssh://lab{path}")

            def shell(*_: str, command: str, **kwargs: str) -> list[str]:
                self.assertNotIn(target.path, command)
                return ["sh", "-c", command]

            with patch.object(Target, "ssh_args", side_effect=shell):
                for issue in (DirectoryIssue.MISSING, DirectoryIssue.NOT_DIRECTORY):
                    result = subprocess.run(terminal.command(target), check=False)
                    self.assertEqual(result.returncode, issue)
                    path.touch()

    def test_saved_command_runs_once_across_directory_failure_and_lost_reply(self) -> None:
        for probe in (41, 42):
            with self.subTest(probe=probe), tempfile.TemporaryDirectory() as folder:
                root = Path(folder).resolve()
                cwd = root / "space ' $(false) é"
                target = Target.parse(f"ssh://lab{cwd}")
                args = ("", "a ; touch injected", "a $(false)", "a' b", "--", "last\n")
                login = terminal.Login(target, True, ("./saved command", *args))

                # Execute the actual remote script locally. Lose the reply only
                # after the first successful launch has had its side effect.
                replies = iter(("", "\nexit 255", ""))

                def shell(*_: str, command: str, **kwargs: str) -> list[str]:
                    return ["sh", "-c", command + next(replies)]

                zmx = root / "zmx"
                zmx.write_text('#!/bin/sh\necho "$2" >> sessions\nshift 2\nexec "$@"\n')
                zmx.chmod(0o700)
                with (
                    patch.dict(os.environ, PATH=f"{root}:{os.environ['PATH']}", SHELL="true"),
                    patch.object(terminal.Login, "probe", return_value=probe),
                    patch.object(Target, "ssh_args", side_effect=shell),
                ):
                    self.assertEqual(login.connect(""), DirectoryIssue.MISSING)
                    cwd.mkdir()
                    script = cwd / "saved command"
                    script.write_text(
                        f"#!{sys.executable}\nimport json,sys\n"
                        "with open('calls', 'a') as f: print(json.dumps(sys.argv[1:]), file=f)\n"
                    )
                    script.chmod(0o700)
                    self.assertEqual(login.connect(""), 255)
                    self.assertEqual(login.connect(""), 0)
                calls = (cwd / "calls").read_text().splitlines()
                self.assertEqual([json.loads(line) for line in calls], [list(args)])
                self.assertFalse((cwd / "injected").exists())
                if probe == 41:
                    first, retry = (cwd / "sessions").read_text().splitlines()
                    self.assertEqual(first, retry)

    def test_ssh_helper_and_project_errors_stay_distinct(self) -> None:
        target = Target.parse("ssh://dev/work")
        for code, summary in (
            (255, "SSH connection failed"),
            (127, "atowm-remote unavailable"),
            (1, "Remote command failed"),
        ):
            with (
                self.subTest(code=code),
                patch(
                    "subprocess.run", return_value=subprocess.CompletedProcess([], code, b"", b"detail")
                ),
                self.assertRaises(RequestError) as error,
            ):
                request(target, "receipt")
            self.assertEqual(error.exception.summary, summary)
            self.assertEqual(str(error.exception), "detail")
            self.assertEqual(isinstance(error.exception, Rejected), code == 127)
        with (
            patch("subprocess.run", side_effect=subprocess.TimeoutExpired("ssh", 12)),
            self.assertRaisesRegex(RequestError, "timed out"),
        ):
            request(target, "receipt")
        with self.assertRaises(Rejected) as rejected:
            response(b'{"status":"error","summary":"Directory not found","error":"missing /work"}')
        self.assertEqual(rejected.exception.summary, "Directory not found")
        self.assertEqual(str(rejected.exception), "missing /work")

    def test_display_pending_is_distinct_from_a_transport_error(self) -> None:
        for reply in ({"status": "pending"}, {"status": "error", "error": "Waiting for remote display"}):
            with self.assertRaises(DisplayPending):
                response(json.dumps(reply).encode())

    def test_close_acknowledgement_is_scoped_to_the_window(self) -> None:
        target = Target.parse("ssh://box")
        for reply, expected in (
            ({"status": "ok"}, "last"),
            ({"status": "ok", "last_window": True}, "last"),
            ({"status": "ok", "last_window": False}, "other"),
            ({"status": "gone"}, "gone"),
        ):
            with self.subTest(reply=reply), patch("atowm_viewer.client.request", return_value=reply):
                self.assertEqual(close_window(target, SESSION, "b" * 32), expected)
        for invalid in ({"status": "ready"}, {"status": "ok", "last_window": "false"}):
            with (
                patch("atowm_viewer.client.request", return_value=invalid),
                self.assertRaises(ValueError),
            ):
                close_window(target, SESSION, "b" * 32)

    def test_attachment_checks_a_receipt_without_an_extra_command(self) -> None:
        target = Target.parse("ssh://box")
        for status in ("gone", "ready"):
            lookup = Lookup("close", "b" * 32)
            payload = dict(op="attach", session=SESSION, check="close", key=lookup.key)
            receipt = dict(status="ok", last_window=True)
            packet = json.dumps(dict(status=status, receipt=receipt)).encode() + b"\nRFB 003.008\n"
            helper = [
                sys.executable,
                "-c",
                f"import sys,json; assert json.loads(sys.stdin.readline())=={payload!r}; sys.stdout.buffer.write({packet!r})",
            ]
            with patch.object(Target, "ssh", return_value=helper) as ssh:
                tunnel = attach(target, SESSION, lookup=lookup)
                self.assertEqual(lookup.reply, receipt)
                ssh.assert_called_once()
                if status == "gone":
                    self.assertIsNone(tunnel)
                else:
                    assert tunnel
                    try:
                        self.assertEqual(tunnel.stream.recv(12), b"RFB 003.008\n")
                    finally:
                        tunnel.stop()

    def test_inconclusive_attachment_cannot_end_a_session(self) -> None:
        for reply in ("", "banner\n", '{"error":"offline"}\n'):
            with (
                self.subTest(reply=reply),
                patch.object(
                    Target,
                    "ssh",
                    return_value=["sh", "-c", 'read -r request; printf %s "$1"', "sh", reply],
                ),
                self.assertRaises((OSError, ValueError)),
            ):
                attach(Target.parse("ssh://box"), SESSION)

    def test_project_shell_exports_only_a_live_forward_and_cleans_up(self) -> None:
        with tempfile.TemporaryDirectory() as folder, socket.socket(socket.AF_UNIX) as listener:
            path = Path(folder).resolve() / "space ' $(false) é"
            path.mkdir()
            shell = path / "login"
            shell.write_text(
                f"#!{sys.executable}\nimport os, sys\n"
                "print(sys.argv[1], os.getcwd(), os.getenv('ATOWM_TOKEN'), os.getenv('ATOWM_SOCKET'))\n"
            )
            shell.chmod(0o700)
            target = Target.parse(f"ssh://lab{path}")
            args = terminal.command(target, "/private/relay")
            remote, local = args[args.index("-R") + 1].split(":")
            self.assertEqual(local, "/private/relay")
            self.assertNotIn(local, args[-1])
            self.assertNotIn("atowm-remote", args[-1])
            # Substitute a sandbox-writable directory for the real sshd socket.
            endpoint = path.parent / "forward"
            command = args[-1].replace(remote, str(endpoint))
            env = dict(ssh_environment(), SHELL=str(shell))

            def run() -> str:
                return subprocess.check_output(["sh", "-c", command], env=env, text=True).strip()

            self.assertEqual(run(), f"-l {path} None None")
            listener.bind(str(endpoint))
            self.assertEqual(run(), f"-l {path} remote {endpoint}")
            self.assertFalse(endpoint.exists())

    def test_zmx_reports_follow_the_newest_login_and_clean_up(self) -> None:
        with tempfile.TemporaryDirectory() as folder, socket.socket(socket.AF_UNIX) as listener:
            path = Path(folder).resolve()
            target = Target.parse(f"ssh://lab{path}")
            session = "atowm-" + "c" * 16
            args = terminal.command(target, "/private/relay", session=session)
            remote = args[args.index("-R") + 1].split(":")[0]
            forward = path / "forward"
            runtime = path / "private runtime"
            runtime.mkdir(mode=0o700)
            stable = runtime / f".{session}.reports"
            command = args[-1].replace(remote, str(forward))
            zmx = path / "zmx"
            zmx.write_text(
                f"#!{sys.executable}\n"
                "import os, sys\n"
                "from pathlib import Path\n"
                "link = Path(os.environ['ATOWM_SOCKET'])\n"
                "assert link.resolve() == Path.cwd() / 'forward'\n"
                "if os.getenv('REPLACEMENT'):\n"
                "    link.unlink()\n"
                "    link.symlink_to('newer')\n"
            )
            zmx.chmod(0o700)
            env = dict(
                ssh_environment(), XDG_RUNTIME_DIR=str(runtime), PATH=f"{path}:{os.environ['PATH']}"
            )
            listener.bind(str(forward))
            subprocess.run(["sh", "-c", command], env=dict(env, REPLACEMENT="yes"), check=True)
            self.assertEqual(stable.readlink(), Path("newer"))
            self.assertFalse(forward.exists())
            with socket.socket(socket.AF_UNIX) as next_login:
                next_login.bind(str(forward))
                subprocess.run(["sh", "-c", command], env=env, check=True)
            self.assertFalse(stable.is_symlink())
            self.assertFalse(forward.exists())

    def test_optional_forwarding_keeps_vnc_and_uses_only_the_private_master(self) -> None:
        target = Target.parse("ssh://box")
        remote = f"/run/user/1000/atowm-vnc-{SESSION}/reports"
        with tempfile.TemporaryDirectory() as folder:
            local = str(Path(folder) / "reports")
            for endpoint in (remote, "1234:localhost:22", remote + ":22"):
                offer = json.dumps(dict(status="reports", socket=endpoint)).encode()
                packet = offer + b'\n{"status":"ready"}\nRFB 003.008\n'
                helper = [
                    sys.executable,
                    "-c",
                    f"import sys,json; assert json.loads(sys.stdin.readline())['reports']=='1'; sys.stdout.buffer.write({packet!r})",
                ]
                with (
                    patch.object(Target, "ssh", return_value=helper) as ssh,
                    patch("subprocess.run", side_effect=subprocess.TimeoutExpired("ssh", 3)) as run,
                    patch.dict(os.environ, ATOWM_TOKEN="private"),
                ):
                    tunnel = attach(target, SESSION, local)
                    assert tunnel
                    try:
                        self.assertEqual(tunnel.stream.recv(12), b"RFB 003.008\n")
                        ssh.assert_called_once_with(control=tunnel.control, master=True)
                        if endpoint == remote:
                            self.assertIn(tunnel.control, run.call_args.args[0])
                            self.assertIn(f"{remote}:{local}", run.call_args.args[0])
                            self.assertNotIn("ATOWM_TOKEN", run.call_args.kwargs["env"])
                        else:
                            run.assert_not_called()
                    finally:
                        tunnel.stop()
