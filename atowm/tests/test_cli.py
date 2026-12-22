import io
import json
import os
import sys
import unittest
from unittest.mock import patch

from atowm.__main__ import cli, main
from atowm_tools.cli import main as hook


class ControllerOutput(unittest.TestCase):
    def test_history_and_report_streams(self) -> None:
        offline = '{"error": "SSH is not connected"}'
        local = '{"error": "This workspace is local"}'
        refused = '{"error": "Invalid or expired scope"}'
        lost = '{"error": "Lost broker reply. Inspect state before retrying.", "outcome": "unknown"}'
        for name, run in (("atowm", cli), ("atowmctl", hook)):
            for args, reply, code, out, err in (
                (["share", "working", "--", "-approval"], b'{"result":"member"}', 0, "member\n", ""),
                (["refresh-apps"], b'{"result":null}', 0, "", ""),
                (["refresh-apps"], offline.encode(), 1, "", offline),
                (["refresh-apps"], local.encode(), 1, "", local),
                (["refresh-apps", "host"], b"", 2, "", '{"error": "unrecognized arguments: host"}'),
                (["remember", "--", "vim", "forecast.py"], b'{"result":null}', 0, "", ""),
                (
                    ["remember", "--cwd"],
                    b"",
                    2,
                    "",
                    '{"error": "argument --cwd: expected one argument"}',
                ),
                (["remember"], refused.encode(), 1, "", refused),
                (["remember"], b"", 1, "", lost),
                (["title", "Weather"], b'{"result":"Active"}', 0, "Active\n" if run is cli else "", ""),
            ):
                with (
                    self.subTest(name=name, args=args, reply=reply),
                    patch.object(sys, "argv", [name, *args]),
                    patch.object(sys, "stdout", new_callable=io.StringIO) as stdout,
                    patch.object(sys, "stderr", new_callable=io.StringIO) as stderr,
                    patch.dict(os.environ, ATOWM_SOCKET="/test", ATOWM_TOKEN="remote"),
                    patch("socket.socket") as socket,
                ):
                    client = socket.return_value.__enter__.return_value
                    client.makefile.return_value.__enter__.return_value.readline.return_value = reply
                    if code:
                        with self.assertRaises(SystemExit) as exit:
                            run()
                        self.assertEqual(exit.exception.code, code)
                    else:
                        run()
                    self.assertEqual(stdout.getvalue(), out)
                    self.assertEqual(stderr.getvalue(), err + "\n" if err else "")
                    self.assertEqual(client.sendall.call_count, 0 if code == 2 else 1)


def parse(*args: str) -> dict[str, object]:
    with (
        patch.object(sys, "argv", ["atowm", *args]),
        patch("atowm.__main__.request", return_value=None) as send,
    ):
        main()
        send.assert_called_once()
        return send.call_args.args[0]


class Status(unittest.TestCase):
    def test_single_json_line(self) -> None:
        result = {
            "title": "Review café\nchanges",
            "pinned": False,
            "snoozed": False,
            "state": {"kind": "working", "started_at": 1700000000},
            "attention": "Continue?\nPlease confirm",
        }
        with (
            patch.object(sys, "argv", ["atowm", "status"]),
            patch.object(sys, "stdout", new_callable=io.StringIO) as stdout,
            patch.object(sys, "stderr", new_callable=io.StringIO) as stderr,
            patch("atowm.__main__.request", return_value=result) as send,
        ):
            cli()
            send.assert_called_once_with({"op": "status"})
            self.assertEqual(stderr.getvalue(), "")
            self.assertEqual(stdout.getvalue().count("\n"), 1)
            self.assertEqual(json.loads(stdout.getvalue()), result)

    def test_error_only_on_stderr(self) -> None:
        for failure, message in (
            (ValueError("Controller lock required"), "Controller lock required"),
            (None, "Expected a workspace status from atowm"),
        ):
            with (
                self.subTest(message=message),
                patch.object(sys, "argv", ["atowm", "status"]),
                patch.object(sys, "stdout", new_callable=io.StringIO) as stdout,
                patch.object(sys, "stderr", new_callable=io.StringIO) as stderr,
                patch("atowm.__main__.request", side_effect=failure, return_value=None),
                self.assertRaises(SystemExit) as error,
            ):
                cli()
            self.assertEqual(error.exception.code, 1)
            self.assertEqual(stdout.getvalue(), "")
            self.assertEqual(stderr.getvalue(), json.dumps({"error": message}) + "\n")


class Separators(unittest.TestCase):
    def test_launch_commands(self) -> None:
        for prefix in (
            ("remember", "--title", "Review"),
            ("tab",),
            ("split", "horizontal"),
        ):
            with self.subTest(prefix=prefix):
                command = ["kitty", "--title", "Two words", "--", "sh", "-c", ""]
                self.assertEqual(parse(*prefix, "--", *command)["command"], command)
                self.assertEqual(parse(*prefix, *command)["command"], command)
                self.assertEqual(parse(*prefix, "--", "--", "--help")["command"], ["--", "--help"])

    def test_remember_uses_the_callers_directory(self) -> None:
        with patch.dict(os.environ, ATOWM_REMOTE_PATH="/work", ATOWM_TOKEN="local"):
            self.assertEqual(parse("remember")["cwd"], os.getcwd())
            self.assertEqual(parse("remember", "--", "agent")["cwd"], os.getcwd())
            saved = parse("remember", "--cwd", "/work/link", "--", "agent")
            self.assertEqual(saved["cwd"], "/work/link")

    def test_text(self) -> None:
        for prefix in (("title",), ("attention",), ("type", "42")):
            with self.subTest(prefix=prefix):
                self.assertEqual(parse(*prefix, "--", "--help")["value"], "--help")

    def test_pointer_options(self) -> None:
        self.assertEqual(parse("click", "42", "0", "10")["button"], "left")
        self.assertEqual(parse("click", "42", "0", "10", "--double")["count"], 2)
        self.assertEqual(parse("scroll", "42", "0", "10", "down")["steps"], 1)
        self.assertEqual(
            parse("drag", "42", "1", "2", "3", "4", "--button", "middle"),
            dict(op="drag", window=42, x=1, y=2, end_x=3, end_y=4, button="middle"),
        )
