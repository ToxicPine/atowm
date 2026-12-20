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
            ("tab", "--tile", "a"),
            ("split", "--tile", "b", "horizontal"),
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
