import unittest

from atowm.scopes.protocol import parse_request


class Protocol(unittest.TestCase):
    def test_invalid_fields_are_rejected_before_dispatch(self) -> None:
        for message in (
            None,
            {"op": "title", "value": 42},
            {"op": "attention", "value": "\ud800"},
            {"op": "tab", "command": "foot"},
            {"op": "tab", "command": [""]},
            {"op": "remember", "command": ["foot", "bad\0arg"]},
            {"op": "split", "axis": "invalid", "command": ["foot"]},
            {"op": "wm", "window": True},
            {"op": "key", "mod": ["invalid"]},
        ):
            with self.subTest(message=message), self.assertRaises(ValueError):
                parse_request(message)
        self.assertEqual(
            parse_request({"op": "tab", "tile": None, "command": ["foot", ""]}),
            {"op": "tab", "command": ["foot", ""]},
        )
