import io
import os
import subprocess
import unittest
from contextlib import nullcontext, redirect_stdout
from unittest.mock import call, patch

from atowm_viewer import Target
from atowm_viewer.terminal import run


class Terminal(unittest.TestCase):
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
        choose.assert_called_once_with("a")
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
                call("a"),
                call("p", 2),
                call("p", 4),
                call("p", 8),
                call("p", 15),
                call("p", 15),
                call("a"),
            ],
        )
        self.assertEqual(ssh.call_count, 6)
        self.assertNotIn("new shell", output.getvalue())
        for attempt in ssh.call_args_list:
            self.assertEqual(attempt.args[0][-3:-1], ["--", "atlas"])
            self.assertEqual(attempt.args[0][0], "ssh")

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
        self.assertEqual(choose.call_args_list, [call(""), call("a")])
        for attempt in ssh.call_args_list[2:]:
            self.assertEqual(attempt.args[0][-2:], ["--", "atlas"])
            self.assertNotIn("-R", attempt.args[0])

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
            self.assertIn("-oControlPath=none", second)
            name = first[-1].split("zmx attach ")[1].split("'")[0]
            names.add(name)
            self.assertIn(f"zmx attach {name}", second[-1])
            self.assertIn(name, output.getvalue())
            self.assertNotIn("new shell", output.getvalue())
            if target.path:
                self.assertIn(f"/tmp/{name}.reports", second[-1])
                self.assertNotEqual(first[first.index("-R") + 1], second[second.index("-R") + 1])
        self.assertEqual(len(names), 3)

    def test_missing_zmx_and_unsupported_shell_give_distinct_warnings(self) -> None:
        for status, expected in ((42, "zmx"), (127, "Plain SSH")):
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
            self.assertIn(expected, output.getvalue())
            self.assertIn("new shell", output.getvalue())
