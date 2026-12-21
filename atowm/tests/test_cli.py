import sys
import unittest
from unittest.mock import patch

from atowm.__main__ import main


def parse(*args: str) -> dict[str, object]:
    with (
        patch.object(sys, "argv", ["atowm", *args]),
        patch("atowm.__main__.request", return_value=None) as send,
    ):
        main()
        send.assert_called_once()
        return send.call_args.args[0]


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
