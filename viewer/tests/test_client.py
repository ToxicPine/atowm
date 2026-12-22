import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch

from atowm_common import icons
from atowm_common.projects import DirectoryError, DirectoryIssue
from atowm_viewer import Target, ssh_environment, terminal
from atowm_viewer.client import (
    DisplayPending,
    Lookup,
    Rejected,
    RemoteApp,
    RemoteSession,
    RequestError,
    Scan,
    attach,
    close_window,
    discover,
    fetch_icons,
    response,
    sessions,
)
from atowm_viewer.project import check_project

SESSION = "a" * 32


class Client(unittest.TestCase):
    def test_workspace_environment(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(Target.from_environment())
            for uri in ("ssh://dev", "ssh://me@[::1]:2222/a%20%3F%23%25"):
                target = Target.parse(uri)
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

    def test_sessions_stay_on_the_queried_login(self) -> None:
        login = Target.parse("ssh://me@[::1]:2222")
        folder = Target.parse("ssh://me@[::1]:2222/a%20%3F%23%25")
        self.assertEqual(Target.parse(folder.uri), folder)
        row = dict(desktop="a", name="Editor", session=SESSION, path=folder.path, destination="other")
        rows = [
            row,
            dict(row, path="/duplicate"),
            dict(row, path="", session="b" * 32),
            dict(row, path="ssh://other", session="c" * 32),
            dict(row, path="/bad\n", session="d" * 32),
            dict(row, session="../other"),
            None,
        ]
        with patch("atowm_viewer.client.request", return_value=dict(sessions=rows)) as request:
            self.assertEqual(
                sessions(login, "/master"),
                [
                    RemoteSession("a", "Editor", SESSION, folder),
                    RemoteSession("a", "Editor", "b" * 32, login),
                ],
            )
            request.assert_called_once_with(
                login, "sessions", control="/master", scan=None, scope="device"
            )

    def test_cancel_scan_stops_in_flight_ssh_and_prevents_another_login(self) -> None:
        target = Target.parse("ssh://lab")
        scan = Scan()
        running = Event()
        communicate = subprocess.Popen.communicate

        def blocked(
            child: subprocess.Popen[bytes], payload: bytes, timeout: int
        ) -> tuple[bytes, bytes]:
            running.set()
            return communicate(child, payload, timeout)

        with (
            ThreadPoolExecutor(max_workers=1) as worker,
            patch.object(
                Target, "ssh", return_value=[sys.executable, "-c", "import time; time.sleep(20)"]
            ),
            patch.object(subprocess.Popen, "communicate", blocked),
        ):
            future = worker.submit(sessions, target, scan=scan)
            self.assertTrue(running.wait(3))
            scan.cancel()
            with self.assertRaises(RequestError):
                future.result(timeout=2)
            with patch("subprocess.Popen") as start, self.assertRaises(RequestError):
                discover(target, scan=scan)
            start.assert_not_called()

    def test_old_helper_explains_how_to_enable_device_recovery(self) -> None:
        with (
            patch(
                "atowm_viewer.client.request", side_effect=Rejected("Remote request failed", "'path'")
            ),
            self.assertRaisesRegex(Rejected, "Update atowm-remote"),
        ):
            sessions(Target.parse("ssh://lab"))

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

    def test_ordinary_login_and_project_directory_need_no_remote_helper(self) -> None:
        login = terminal.command(Target.parse("ssh://me@lab"))
        self.assertEqual(login[:2], ["ssh", "-t"])
        self.assertEqual(login[-2:], ["--", "me@lab"])
        self.assertIn("-oControlPath=none", login)
        self.assertIn("-oServerAliveInterval=5", login)
        self.assertIn("-oServerAliveCountMax=2", login)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder).resolve() / "space ' $(false) é"
            path.mkdir()
            shell = path.parent / "login"
            shell.write_text(f"#!{sys.executable}\nimport os, sys\nprint(sys.argv[1], os.getcwd())\n")
            shell.chmod(0o700)
            target = Target.parse(f"ssh://lab{path}")
            command = terminal.command(target)[-1]
            self.assertNotIn("atowm-remote", command)
            result = subprocess.check_output(
                ["sh", "-c", command], env={**os.environ, "SHELL": str(shell)}, text=True
            )
            self.assertEqual(result.strip(), f"-l {path}")

    def test_project_check_and_kitty_agree_without_a_helper(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder).resolve() / "a ' $(false) é"
            target = Target.parse(f"ssh://lab{path}")

            def shell(*_: str, command: str, **kwargs: str) -> list[str]:
                self.assertNotIn(target.path, command)
                return ["sh", "-c", command]

            with patch.object(Target, "ssh_args", side_effect=shell):
                for issue in (DirectoryIssue.MISSING, DirectoryIssue.NOT_DIRECTORY):
                    with self.assertRaises(DirectoryError) as error:
                        check_project(target, "none")
                    self.assertIn(str(path), str(error.exception))
                    result = subprocess.run(terminal.command(target), check=False)
                    self.assertEqual(result.returncode, issue)
                    path.touch()
                path.unlink()
                path.mkdir()
                check_project(target, "none")

    def test_history_checks_and_runs_literal_arguments_in_the_saved_remote_directory(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            target = Target.parse(f"ssh://lab{root}")
            cwd = root / "space ' $(false) é"
            exe = "./saved command"
            program = (exe, "", "a ; touch injected", "a $(false)", "a' b", "--", "last\n")

            def shell(*_: str, command: str, **kwargs: str) -> list[str]:
                return ["sh", "-c", command]

            with patch.object(Target, "ssh_args", side_effect=shell):
                with self.assertRaisesRegex(DirectoryError, "Directory not found") as error:
                    check_project(target, "none", cwd=str(cwd), executable=exe)
                self.assertIn(str(cwd), str(error.exception))
                cwd.mkdir()
                with self.assertRaisesRegex(ValueError, "Command unavailable"):
                    check_project(target, "none", cwd=str(cwd), executable=exe)
                script = cwd / exe
                script.write_text(
                    f"#!{sys.executable}\nimport json,sys\nprint(json.dumps(sys.argv[1:]))"
                )
                script.chmod(0o700)
                check_project(target, "none", cwd=str(cwd), executable=exe)
                self.assertFalse((cwd / "injected").exists())
                argv = terminal.command(Target.parse(f"ssh://lab{cwd}"), program=program)
                self.assertNotIn("touch injected", argv[-1])
                self.assertEqual(json.loads(subprocess.check_output(argv)), list(program[1:]))
                self.assertFalse((cwd / "injected").exists())

    def test_unverified_paths_and_pathless_logins_never_block_creation(self) -> None:
        with patch("subprocess.run") as ssh:
            check_project(Target.parse("ssh://dev"), "none")
            ssh.assert_not_called()
            target = Target.parse("ssh://dev/work")
            for code in (255, 127, 43):
                ssh.return_value = subprocess.CompletedProcess([], code, b"")
                check_project(target, "none")
            ssh.side_effect = subprocess.TimeoutExpired("ssh", 2)
            check_project(target, "none")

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
                discover(target)
            self.assertEqual(error.exception.summary, summary)
            self.assertEqual(str(error.exception), "detail")
            self.assertEqual(isinstance(error.exception, Rejected), code == 127)
        with (
            patch("subprocess.run", side_effect=subprocess.TimeoutExpired("ssh", 12)),
            self.assertRaisesRegex(RequestError, "timed out"),
        ):
            discover(target)
        with self.assertRaises(Rejected) as rejected:
            response(b'{"status":"error","summary":"Directory not found","error":"missing /work"}')
        self.assertEqual(rejected.exception.summary, "Directory not found")
        self.assertEqual(str(rejected.exception), "missing /work")

    def test_only_data_goes_over_stdin(self) -> None:
        target = Target.parse("ssh://box/dir with ' $(touch x)")
        self.assertNotIn(target.path, terminal.command(target)[-1])
        rows = [
            dict(desktop="id", name="App", command="untrusted"),
            dict(desktop="id", name="Duplicate"),
            dict(desktop="malformed", name="\ud800"),
            dict(desktop="bad", name="Broken", session=".."),
            dict(desktop="id", name="Running copy", session=SESSION),
            dict(desktop="bad", name=None),
        ]
        result = subprocess.CompletedProcess([], 0, json.dumps(dict(status="ok", apps=rows)).encode())
        with (
            patch.dict(os.environ, ATOWM_TOKEN="private"),
            patch("subprocess.run", return_value=result) as run,
        ):
            (app,) = discover(target).apps
        self.assertEqual((app.desktop, app.name), ("id", "App"))
        self.assertNotIn(target.path, " ".join(run.call_args.args[0]))
        self.assertNotIn("ATOWM_TOKEN", run.call_args.kwargs["env"])
        self.assertEqual(json.loads(run.call_args.kwargs["input"]), dict(op="list", path=""))

    def test_revalidate_only_reuses_an_exact_revision(self) -> None:
        target = Target.parse("ssh://box")
        revision = "a" * 32
        with patch("atowm_viewer.client.request") as send:
            send.return_value = dict(revision=revision, apps=[])
            menu = discover(target)
            send.return_value = dict(revision=revision)
            self.assertIs(discover(target, "/master", menu), menu)
            send.assert_called_with(
                target, "list", control="/master", scan=None, path="", revision=revision
            )
            with self.assertRaises(ValueError):
                discover(target)
            for invalid in (None, [], "bad", "b" * 32):
                send.return_value = dict(revision=invalid)
                with self.assertRaises(ValueError):
                    discover(target, previous=menu)
            # A helper without revision support always supplies a complete list.
            send.return_value = dict(apps=[dict(desktop="id", name="App")])
            fresh = discover(target, previous=menu)
            self.assertEqual(fresh.revision, "")
            self.assertEqual(fresh.apps[0].name, "App")

    def test_artwork_is_optional_and_only_requested_revisions_are_accepted(self) -> None:
        target = Target.parse("ssh://box")
        rows = [
            dict(desktop=f"app-{index}", name="App", icon=value)
            for index, value in enumerate(("../path", None, [], "a" * 32))
        ]
        with patch("atowm_viewer.client.request", return_value=dict(apps=rows)):
            self.assertEqual([app.icon for app in discover(target).apps], ["", "", "", "a" * 32])
        a = RemoteApp("a.desktop", "A", "", "", "a" * 32)
        b = RemoteApp("b.desktop", "B", "", "", "b" * 32)
        pixels = bytes(icons.PIXELS)
        encoded = icons.pack(pixels)
        for invalid in (
            123,
            "!",
            encoded[:-4],
            encoded * 2,
            base64.b64encode(zlib.compress(pixels + b"x")).decode(),
        ):
            reply = {a.icon: encoded, b.icon: invalid, "c" * 32: encoded}
            with patch("atowm_viewer.client.request", return_value=dict(icons=reply)) as send:
                art = fetch_icons(target, (a, b), "/master")
                self.assertEqual(list(art), [a.icon])
                self.assertEqual(art[a.icon].pixels, pixels)
                self.assertEqual(art[a.icon].compressed, base64.b64decode(encoded))
                send.assert_called_once_with(
                    target, "icons", control="/master", scan=None, desktops="a.desktop\nb.desktop"
                )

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

    def test_project_shell_exports_only_a_live_forward_and_cleans_up(self) -> None:
        with tempfile.TemporaryDirectory() as folder, socket.socket(socket.AF_UNIX) as listener:
            path = Path(folder).resolve()
            shell = path / "login"
            shell.write_text(
                f"#!{sys.executable}\nimport os\nprint(os.getenv('ATOWM_TOKEN'),os.getenv('ATOWM_SOCKET'))\n"
            )
            shell.chmod(0o700)
            target = Target.parse(f"ssh://lab{path}")
            args = terminal.command(target, "/private/relay")
            remote, local = args[args.index("-R") + 1].split(":")
            self.assertEqual(local, "/private/relay")
            self.assertNotIn(local, args[-1])
            self.assertNotIn("atowm-remote", args[-1])
            # Substitute a sandbox-writable directory for the real sshd socket.
            endpoint = path / "forward"
            command = args[-1].replace(remote, str(endpoint))
            env = dict(ssh_environment(), SHELL=str(shell))

            def run() -> str:
                return subprocess.check_output(["sh", "-c", command], env=env, text=True).strip()

            self.assertEqual(run(), "None None")
            listener.bind(str(endpoint))
            self.assertEqual(run(), f"remote {endpoint}")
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
