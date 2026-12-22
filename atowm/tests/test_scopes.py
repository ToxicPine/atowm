import socket
import unittest
from concurrent.futures import Future
from unittest.mock import Mock, patch

from atowm.scopes.native import gesture
from atowm.scopes.protocol import Request, parse_request
from atowm.session import sway
from atowm.session.placement import Placement
from atowm_common.protocol import OutcomeUnknown


class Protocol(unittest.TestCase):
    def test_invalid_fields_are_rejected_before_dispatch(self) -> None:
        for message in (
            None,
            {"op": "display"},
            {"op": "share"},
            {"op": "share", "state": "close"},
            {"op": "share", "state": "working", "command": ["false"]},
            {"op": "status", "value": "working"},
            {"op": "windows", "button": "right"},
            {"op": "tree", "tile": None},
            {"op": "title", "value": 42},
            {"op": "attention", "value": "\ud800"},
            {"op": "tab", "command": "kitty"},
            {"op": "tab", "command": [""]},
            {"op": "remember", "command": ["kitty", "bad\0arg"]},
            {"op": "split", "axis": "invalid", "command": ["kitty"]},
            {"op": "wm", "window": True},
            {"op": "tab", "anchor": True, "command": ["kitty"]},
            {"op": "tab", "anchor": 42, "tile": "tile", "command": ["kitty"]},
            {"op": "split", "anchor": 42, "axis": "horizontal", "app": "a", "command": ["kitty"]},
            {"op": "tab", "fork": True, "command": ["kitty"]},
            {"op": "tab", "anchor": 42, "wait_for_tiled": 1, "command": ["kitty"]},
            {"op": "resize", "window": 42, "percent": 100},
            {"op": "resize", "window": 42, "percent": True},
            {"op": "place", "window": 42, "position": "left", "anchor": 42},
            {"op": "place", "window": 42, "position": "left; focus", "anchor": 43},
            {"op": "swap", "window": 42},
            {"op": "swap", "window": 42, "other": 42},
            {"op": "swap", "window": 42, "other": "1; focus"},
            {"op": "wm", "window": 42, "action": "focus", "anchor": 43},
            {"op": "capture"},
            {"op": "type", "window": 3},
            {"op": "key", "window": 3, "command": "Return"},
            {"op": "click", "window": 3, "x": True, "y": 9},
        ):
            with self.subTest(message=message), self.assertRaises(ValueError):
                parse_request(message)
        self.assertEqual(
            parse_request({"op": "tab", "command": ["kitty", ""]}),
            {"op": "tab", "command": ["kitty", ""]},
        )

    def test_input_is_data_in_sway_commands(self) -> None:
        self.assertEqual(
            gesture({"window": 1, "op": "type", "value": ";,$ "}), "key U003B U002C U0024 U0020"
        )
        self.assertEqual(
            gesture({"window": 1, "op": "key", "command": ["Ctrl+l", "Return"]}), "key Ctrl+l Return"
        )
        self.assertEqual(gesture({"window": 1, "op": "click", "x": 0, "y": 2}), "click 0 2 left 1")
        self.assertEqual(
            gesture({"window": 1, "op": "scroll", "x": 0, "y": 2, "direction": "left", "steps": 100}),
            "scroll 0 2 left 100",
        )
        self.assertEqual(
            gesture(
                {"window": 1, "op": "drag", "x": 0, "y": 2, "end_x": 5, "end_y": 7, "button": "right"}
            ),
            "drag 0 2 5 7 right",
        )
        invalid: list[Request] = [
            {"op": "key", "command": ["a; exit"]},
            {"op": "key", "command": ["a"] * 257},
            {"op": "key", "command": []},
            {"op": "type", "value": "first\nsecond"},
            {"op": "type", "value": "a" * 257},
            {"op": "click", "x": 0, "y": 2, "button": "left; exit"},
            {"op": "click", "x": 0, "y": 2, "count": True},
            {"op": "click", "x": 0, "y": 2, "count": 3},
            {"op": "drag", "x": 0, "y": 2, "end_x": 5},
            {"op": "drag", "x": 0, "y": 2, "end_x": 5, "end_y": 7, "count": 2},
            {"op": "scroll", "x": 0, "y": 2, "direction": "left", "steps": 0},
            {"op": "scroll", "x": 0, "y": 2, "direction": "down", "steps": 101},
            {"op": "scroll", "x": 0, "y": 2, "direction": "up; exit", "steps": 1},
            {"op": "click", "x": -1, "y": 0},
        ]
        for req in invalid:
            with self.subTest(req=req), self.assertRaises(ValueError):
                req["window"] = 1
                gesture(req)


class Acknowledgements(unittest.TestCase):
    def test_missing_or_invalid_reply_never_kills_the_application(self) -> None:
        for packet in (b"", b"OK 1", b"ERROR " + b"x" * 256):
            placement = Placement.__new__(Placement)
            placement.fork = True
            placement.result = Future()
            placement.channel, peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            with self.subTest(packet=packet), peer, placement.channel, patch("os.killpg") as kill:
                peer.sendall(packet)
                peer.shutdown(socket.SHUT_WR)
                placement.wait(Mock(pid=321))
                with self.assertRaises(OutcomeUnknown):
                    placement.result.result()
                kill.assert_not_called()

    def test_edits_require_one_acknowledgement(self) -> None:
        for reply in ([], [{"success": True}] * 2):
            with patch("atowm_common.sway.query", return_value=reply), self.assertRaises(OutcomeUnknown):
                sway.edit("test")
