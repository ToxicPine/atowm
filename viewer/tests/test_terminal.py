import os
import subprocess
import unittest
from contextlib import nullcontext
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
                side_effect=[subprocess.CompletedProcess([], code) for code in (255, 0)],
            ) as ssh,
        ):
            run(target, project_shell=True)
        relay.assert_called_once()
        choose.assert_called_once_with("a")
        first, second = ssh.call_args_list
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
            patch("builtins.print"),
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
        for attempt in ssh.call_args_list:
            self.assertEqual(attempt.args[0][-2:], ["--", "atlas"])
            self.assertEqual(attempt.args[0][0], "ssh")

    def test_plain_login_fallback_stays_plain_after_an_outage(self) -> None:
        with (
            patch("atowm_viewer.terminal.reports", return_value=nullcontext("/relay")),
            patch("atowm_viewer.terminal.choose", return_value="enter") as choose,
            patch("builtins.print"),
            patch(
                "subprocess.run",
                side_effect=[subprocess.CompletedProcess([], code) for code in (1, 255, 0)],
            ) as ssh,
        ):
            run(Target.parse("ssh://atlas/missing"), project_shell=True)
        self.assertEqual(choose.call_args_list, [call(""), call("a")])
        for attempt in ssh.call_args_list[1:]:
            self.assertEqual(attempt.args[0][-2:], ["--", "atlas"])
            self.assertNotIn("-R", attempt.args[0])

    def test_logout_or_child_termination_closes_immediately(self) -> None:
        for code in (0, -15):
            with (
                self.subTest(code=code),
                patch("atowm_viewer.terminal.choose") as choose,
                patch("builtins.print"),
                patch("subprocess.run", return_value=subprocess.CompletedProcess([], code)) as ssh,
            ):
                run(Target.parse("ssh://atlas"), project_shell=False)
                ssh.assert_called_once()
                choose.assert_not_called()
