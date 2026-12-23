import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from contextlib import nullcontext, redirect_stdout
from unittest.mock import call, patch

from atowm_common.projects import DirectoryIssue
from atowm_viewer import Target, zmx
from atowm_viewer.__main__ import main, terminal
from atowm_viewer.terminal import SAVED_COMMAND, choose, run

RETRY = ("Enter", "Retry now")
AUTO = ("A", "Keep retrying")
PAUSE = ("P", "Pause retries")
PLAIN = ("Enter", "Log in without the project")


class Terminal(unittest.TestCase):
    def test_invalid_arguments_fail_before_ssh_or_gtk(self) -> None:
        invalid = "argument uri: Use ssh://[user@]host[:port][/directory]"
        for entry, args, message in (
            (terminal, ["atlas"], invalid),
            (terminal, ["--cwd", "src", "ssh://atlas"], "Invalid remote directory"),
            (main, ["atlas", "a" * 32, "Editor"], invalid),
            (main, ["ssh://atlas", "bad", "Editor"], "Invalid display ID"),
        ):
            with (
                self.subTest(args=args),
                patch.object(sys, "argv", ["command", *args]),
                patch.object(sys, "stdout", new_callable=io.StringIO) as stdout,
                patch.object(sys, "stderr", new_callable=io.StringIO) as stderr,
                self.assertRaises(SystemExit) as error,
            ):
                entry()
            self.assertEqual(error.exception.code, 2)
            self.assertEqual(stdout.getvalue(), "")
            self.assertEqual(stderr.getvalue(), json.dumps({"error": message}) + "\n")

    def test_resumed_ssh_command_and_exit_status(self) -> None:
        args = ["atowm-ssh", "--cwd", "/work/sub", "ssh://dev:2222/work", "--", "tool", "--", ""]
        with patch.object(sys, "argv", args), patch("atowm_viewer.__main__.run") as start:
            terminal()
            start.assert_called_once_with(
                Target("dev", 2222, "/work/sub"), project_shell=True, program=("tool", "--", "")
            )
        target = Target.parse("ssh://me@[::1]:2222/a%20b")
        with (
            patch.dict(os.environ, target.environment()),
            patch.object(sys, "argv", ["atowm-ssh", "@workspace", "--", "tool", "--", "a b", ""]),
            patch("atowm_viewer.__main__.run") as start,
        ):
            terminal()
            start.assert_called_once_with(target, project_shell=True, program=("tool", "--", "a b", ""))
        result = subprocess.run(
            ["sh", "-c", SAVED_COMMAND, "sh", "sh", "-c", "exit 7"],
            input="\n",
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("status 7", result.stdout)

    def test_countdown_in_a_narrow_terminal(self) -> None:
        master, slave = os.openpty()
        with (
            os.fdopen(master, "rb"),
            os.fdopen(slave) as tty,
            patch("sys.stdin", tty),
            patch("shutil.get_terminal_size", return_value=os.terminal_size((24, 12))),
            patch("time.monotonic", side_effect=[0, 0, 1, 2]),
            patch("select.select", return_value=([], [], [])),
            redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(choose(RETRY, PAUSE, delay=2), "retry")
        screen = output.getvalue()
        self.assertIn("Retry now\n", screen)
        self.assertIn("Pause retries\n", screen)
        self.assertIn("Trying again in 2s", screen)
        self.assertIn("Trying again in 1s", screen)
        self.assertTrue(screen.endswith("\033[?25h"))

    def test_retry_keeps_the_project_and_replaces_only_the_ssh_connection(self) -> None:
        target = Target.parse("ssh://sam@atlas:2200/work/space here")
        with (
            patch.dict(os.environ, ATOWM_TOKEN="private"),
            patch("atowm_viewer.terminal.reports", return_value=nullcontext("/relay")) as relay,
            patch("atowm_viewer.terminal.choose", return_value="enter") as choose,
            patch("builtins.print"),
            patch(
                "subprocess.run",
                side_effect=[subprocess.CompletedProcess([], code) for code in (42, 255, 0)],
            ) as ssh,
        ):
            run(target, project_shell=True)
        relay.assert_called_once()
        choose.assert_called_once_with(RETRY, AUTO)
        probe, first, second = ssh.call_args_list
        self.assertIn("command -v zmx", probe.args[0][-1])
        self.assertNotIn("-R", probe.args[0])
        sockets = []
        for attempt in (first, second):
            argv = attempt.args[0]
            self.assertEqual(argv[0], "ssh")
            self.assertEqual(argv[argv.index("-p") + 1], "2200")
            self.assertEqual(argv[-2], "sam@atlas")
            self.assertIn('cd "', argv[-1])
            self.assertNotIn("ATOWM_TOKEN", attempt.kwargs["env"])
            sockets.append(argv[argv.index("-R") + 1])
        self.assertNotEqual(*sockets)
        self.assertTrue(all(s.endswith(":/relay") for s in sockets))

    def test_automatic_retries_back_off_pause_and_quit_without_a_shell(self) -> None:
        with (
            patch(
                "atowm_viewer.terminal.choose",
                side_effect=["a", "retry", "retry", "retry", "retry", "p", "q"],
            ) as choose,
            redirect_stdout(io.StringIO()) as output,
            patch("subprocess.run", return_value=subprocess.CompletedProcess([], 255)) as ssh,
        ):
            run(Target.parse("ssh://atlas"), project_shell=False)
        self.assertEqual(
            choose.call_args_list,
            [
                call(RETRY, AUTO),
                call(RETRY, PAUSE, delay=2),
                call(RETRY, PAUSE, delay=4),
                call(RETRY, PAUSE, delay=8),
                call(RETRY, PAUSE, delay=15),
                call(RETRY, PAUSE, delay=15),
                call(RETRY, AUTO),
            ],
        )
        self.assertEqual(ssh.call_count, 6)
        self.assertEqual(output.getvalue().count("Couldn’t connect"), 1)
        self.assertIn("This terminal won’t reconnect on its own.", output.getvalue())
        self.assertNotIn("new session", output.getvalue())
        for attempt in ssh.call_args_list:
            self.assertEqual(attempt.args[0][-3:-1], ["--", "atlas"])
            self.assertEqual(attempt.args[0][0], "ssh")

    def test_background_action_reports_the_retry_prompt_once_without_replaying(self) -> None:
        with (
            patch("atowm_viewer.terminal.reports", return_value=nullcontext("/local")),
            patch("atowm_viewer.terminal.request") as report,
            patch("atowm_viewer.terminal.choose", side_effect=["a", "retry", "q"]),
            redirect_stdout(io.StringIO()),
            patch(
                "subprocess.run",
                side_effect=[subprocess.CompletedProcess([], code) for code in (42, 255, 255, 255)],
            ) as ssh,
        ):
            run(
                Target.parse("ssh://atlas/project"),
                project_shell=True,
                program=("atowm-take-action", "id"),
            )
        self.assertEqual([c.args[0]["op"] for c in report.call_args_list], ["lock", "attention"])
        self.assertIn("atlas", report.call_args_list[-1].args[0]["value"])
        _, first, second, third = ssh.call_args_list
        self.assertIn(SAVED_COMMAND, first.args[0][-1])
        for reconnect in (second, third):
            self.assertNotIn(SAVED_COMMAND, reconnect.args[0][-1])

    def test_automatic_retry_warns_once_when_the_first_login_was_offline(self) -> None:
        with (
            patch("atowm_viewer.terminal.choose", side_effect=["a", "retry", "q"]),
            redirect_stdout(io.StringIO()) as output,
            patch(
                "subprocess.run",
                side_effect=[subprocess.CompletedProcess([], code) for code in (255, 42, 255, 255)],
            ),
        ):
            run(Target.parse("ssh://atlas"), project_shell=False)
        self.assertEqual(output.getvalue().count("new session"), 1)

    def test_directory_failure_offers_project_retry_without_reconnecting_automatically(self) -> None:
        with (
            patch("atowm_viewer.terminal.reports", return_value=nullcontext("/local")),
            patch("atowm_viewer.terminal.request") as report,
            patch("atowm_viewer.terminal.choose", side_effect=["r", "enter"]) as choose,
            redirect_stdout(io.StringIO()) as output,
            patch(
                "subprocess.run",
                side_effect=[
                    subprocess.CompletedProcess([], code)
                    for code in (42, DirectoryIssue.MISSING, DirectoryIssue.DENIED, 0)
                ],
            ) as ssh,
        ):
            run(
                Target.parse("ssh://atlas/weather"),
                project_shell=True,
                program=("atowm-take-action", "id"),
            )
        self.assertEqual(
            report.call_args.args[0], dict(op="attention", value="Check the terminal on atlas.")
        )
        for attempt in ssh.call_args_list[1:3]:
            self.assertIn(SAVED_COMMAND, attempt.args[0][-1])
        self.assertEqual(choose.call_args_list, [call(("R", "Try folder again"), PLAIN)] * 2)
        self.assertIn("Directory not found · /weather", output.getvalue())
        self.assertIn("Directory access denied · /weather", output.getvalue())
        self.assertNotIn("SSH disconnected", output.getvalue())
        self.assertEqual(ssh.call_args.args[0][-2:], ["--", "atlas"])

    def test_plain_login_fallback_stays_plain_after_an_outage(self) -> None:
        with (
            patch("atowm_viewer.terminal.reports", return_value=nullcontext("/relay")),
            patch("atowm_viewer.terminal.choose", return_value="enter") as choose,
            patch("builtins.print"),
            patch(
                "subprocess.run",
                side_effect=[subprocess.CompletedProcess([], code) for code in (41, 1, 255, 0)],
            ) as ssh,
        ):
            run(Target.parse("ssh://atlas/missing"), project_shell=True)
        self.assertEqual(choose.call_args_list, [call(PLAIN), call(RETRY, AUTO)])
        for attempt in ssh.call_args_list[2:]:
            self.assertEqual(attempt.args[0][-2:], ["--", "atlas"])
            self.assertNotIn("-R", attempt.args[0])

    def test_pathless_login_explains_the_zmx_fallback(self) -> None:
        with (
            patch("atowm_viewer.terminal.choose", return_value="enter") as choose,
            redirect_stdout(io.StringIO()) as output,
            patch(
                "subprocess.run", side_effect=[subprocess.CompletedProcess([], c) for c in (41, 1, 0)]
            ),
        ):
            run(Target.parse("ssh://atlas"), project_shell=False)
        choose.assert_called_once_with(("Enter", "Log in without zmx"))
        self.assertIn("Could not open your zmx session.", output.getvalue())
        self.assertNotIn("project", output.getvalue())

    def test_logout_or_child_termination_closes_immediately(self) -> None:
        for code in (0, -15):
            with (
                self.subTest(code=code),
                patch("atowm_viewer.terminal.choose") as choose,
                patch("builtins.print"),
                patch(
                    "subprocess.run",
                    side_effect=[subprocess.CompletedProcess([], c) for c in (42, code)],
                ) as ssh,
            ):
                run(Target.parse("ssh://atlas"), project_shell=False)
                self.assertEqual(ssh.call_count, 2)
                choose.assert_not_called()

    def test_zmx_reattaches_per_terminal_including_pathless_logins(self) -> None:
        names = set()
        for uri in ("ssh://dev", "ssh://dev/work", "ssh://dev/work"):
            with (
                patch("atowm_viewer.terminal.reports", return_value=nullcontext("/relay")),
                patch("atowm_viewer.terminal.choose", return_value="enter"),
                redirect_stdout(io.StringIO()) as output,
                patch(
                    "subprocess.run",
                    side_effect=[subprocess.CompletedProcess([], c) for c in (41, 255, 0)],
                ) as ssh,
            ):
                target = Target.parse(uri)
                run(target, project_shell=bool(target.path))
            probe, first, second = [c.args[0] for c in ssh.call_args_list]
            control = next(a for a in probe if a.startswith("-oControlPath="))
            self.assertIn(control, first)
            self.assertNotIn(control, second)
            self.assertIn("-M", second)
            self.assertIn("-oControlPersist=5", second)
            name = first[-1].split("zmx attach ")[1].split()[0]
            names.add(name)
            self.assertIn(f"zmx attach {name}", second[-1])
            self.assertIn("zmx will bring back your open programs", output.getvalue())
            self.assertIn("Closing this window asks the server to end that session.", output.getvalue())
            self.assertNotIn(name, output.getvalue())
            self.assertNotIn("new session", output.getvalue())
            if target.path:
                self.assertIn(f"${{XDG_RUNTIME_DIR:-$HOME}}/.{name}.reports", second[-1])
                self.assertNotEqual(first[first.index("-R") + 1], second[second.index("-R") + 1])
        self.assertEqual(len(names), 3)

    def test_kitty_hangup_closes_only_its_session_on_the_authenticated_connection(self) -> None:
        target = Target.parse("ssh://sam@dev:2222")
        previous = signal.getsignal(signal.SIGHUP)

        def ssh(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
            if "zmx attach" in argv[-1]:
                signal.raise_signal(signal.SIGHUP)
            return subprocess.CompletedProcess(argv, 41 if "command -v" in argv[-1] else 0)

        with (
            patch.dict(os.environ, ATOWM_TOKEN="private"),
            patch("subprocess.run", side_effect=ssh) as calls,
            patch("builtins.print"),
        ):
            run(target, project_shell=False)
        self.assertEqual(signal.getsignal(signal.SIGHUP), previous)
        _, attach, close = calls.call_args_list
        name = attach.args[0][-1].split("zmx attach ")[1].split()[0]
        control = next(a for a in attach.args[0] if a.startswith("-oControlPath="))
        self.assertNotEqual(control, "-oControlPath=none")
        self.assertIn(control, close.args[0])
        self.assertEqual(close.args[0][-2:], ["sam@dev", f"sh -c 'zmx kill {name}'"])
        self.assertNotIn("-R", close.args[0])
        self.assertNotIn("ATOWM_TOKEN", close.kwargs["env"])

    def test_ctrl_c_at_the_retry_prompt_closes_the_persistent_session(self) -> None:
        target = Target.parse("ssh://dev/project")
        with (
            patch("builtins.print"),
            patch("atowm_viewer.terminal.choose", side_effect=KeyboardInterrupt),
            patch("atowm_viewer.zmx.close") as close,
            patch(
                "subprocess.run",
                side_effect=[subprocess.CompletedProcess([], code) for code in (41, 255)],
            ) as ssh,
        ):
            run(target, project_shell=True)
        name = ssh.call_args.args[0][-1].split("zmx attach ")[1].split()[0]
        close.assert_called_once_with(target, name, "none")

    def test_offline_close_survives_transport_failure_until_the_same_login_returns(self) -> None:
        target = Target.parse("ssh://sam@dev:2222/project")
        with (
            tempfile.TemporaryDirectory() as runtime,
            patch.dict(os.environ, XDG_RUNTIME_DIR=runtime),
            patch("atowm_viewer.terminal.choose", return_value="q"),
            patch("builtins.print"),
            patch(
                "subprocess.run",
                side_effect=[subprocess.CompletedProcess([], code) for code in (41, 255, 255, 1)],
            ) as ssh,
        ):
            run(target, project_shell=True)
            self.assertEqual(ssh.call_count, 2)
            name = ssh.call_args.args[0][-1].split("zmx attach ")[1].split()[0]
            for other in ("ssh://kim@dev:2222", "ssh://sam@dev", "ssh://sam@other:2222"):
                target = Target.parse(other)
                zmx.flush(zmx.pending(target), target, "/other")
            self.assertEqual(ssh.call_count, 2)
            host = Target.parse("ssh://sam@dev:2222")
            directory = zmx.pending(host)
            self.assertFalse(zmx.flush(directory, host, "/broken"))
            self.assertTrue(zmx.flush(directory, host, "/new"))
            self.assertTrue(zmx.flush(directory, host, "/again"))
            self.assertEqual(ssh.call_count, 4)
            for attempt in ssh.call_args_list[2:]:
                self.assertEqual(attempt.args[0][-1], f"sh -c 'zmx kill {name}'")
                self.assertIn("-oBatchMode=yes", attempt.args[0])

    def test_queued_terminal_closes_share_a_round_trip_and_retry_by_session(self) -> None:
        host = Target.parse("ssh://dev")
        names = [f"atowm-{i:016x}" for i in range(3)]
        with (
            tempfile.TemporaryDirectory() as runtime,
            patch.dict(os.environ, XDG_RUNTIME_DIR=runtime),
            patch(
                "subprocess.run", side_effect=[subprocess.CompletedProcess([], c) for c in (255, 0)]
            ) as ssh,
        ):
            for name in [*names, names[0]]:
                zmx.close(host, name)
            directory = zmx.pending(host)
            assert directory
            (directory / "invalid; ignored").touch()
            self.assertFalse(zmx.flush(directory, host, "/broken"))
            self.assertTrue(zmx.flush(directory, host, "/new"))
            self.assertTrue(zmx.flush(directory, host, "/again"))
            self.assertEqual(ssh.call_count, 2)
            for attempt in ssh.call_args_list:
                script = attempt.args[0][-1].removeprefix("sh -c '").removesuffix("'")
                self.assertCountEqual(script.split("; "), [f"zmx kill {name}" for name in names])

    def test_missing_zmx_and_unsupported_shell_give_distinct_warnings(self) -> None:
        for status, expected in ((42, "can’t find zmx"), (127, "plain SSH login")):
            with (
                self.subTest(status=status),
                patch("atowm_viewer.terminal.choose", return_value="q"),
                redirect_stdout(io.StringIO()) as output,
                patch(
                    "subprocess.run",
                    side_effect=[subprocess.CompletedProcess([], c) for c in (status, 255)],
                ) as ssh,
            ):
                run(Target.parse("ssh://dev"), project_shell=False)
            self.assertEqual(ssh.call_args.args[0][-2:], ["--", "dev"])
            self.assertIn("Warning", output.getvalue())
            self.assertIn("won’t bring back your open programs", output.getvalue())
            self.assertIn(expected, output.getvalue())
            self.assertIn("new session", output.getvalue())
