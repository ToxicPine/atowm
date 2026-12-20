import unittest

from atowm.scopes.native import gesture
from atowm.scopes.protocol import Request, parse_request


class Protocol(unittest.TestCase):
    def test_invalid_fields_are_rejected_before_dispatch(self) -> None:
        for message in (
            None,
            {"op": "title", "value": 42},
            {"op": "attention", "value": "\ud800"},
            {"op": "tab", "command": "kitty"},
            {"op": "tab", "command": [""]},
            {"op": "remember", "command": ["kitty", "bad\0arg"]},
            {"op": "split", "axis": "invalid", "command": ["kitty"]},
            {"op": "wm", "window": True},
            {"op": "capture"},
            {"op": "type", "window": 3},
            {"op": "key", "window": 3, "command": "Return"},
            {"op": "click", "window": 3, "x": True, "y": 9},
        ):
            with self.subTest(message=message), self.assertRaises(ValueError):
                parse_request(message)
        self.assertEqual(
            parse_request({"op": "tab", "tile": None, "command": ["kitty", ""]}),
            {"op": "tab", "command": ["kitty", ""]},
        )

    def test_input_is_data_in_sway_commands(self) -> None:
        self.assertEqual(gesture({"op": "type", "value": ";,$ "}), "key U003B U002C U0024 U0020")
        self.assertEqual(gesture({"op": "key", "command": ["Ctrl+l", "Return"]}), "key Ctrl+l Return")
        invalid: list[Request] = [
            {"op": "key", "command": ["a; exit"]},
            {"op": "key", "command": ["a"] * 257},
            {"op": "key", "command": []},
            {"op": "type", "value": "first\nsecond"},
            {"op": "type", "value": "a" * 257},
            {"op": "click", "x": -1, "y": 0},
        ]
        for req in invalid:
            with self.subTest(req=req), self.assertRaises(ValueError):
                gesture(req)
