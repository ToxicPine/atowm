"""Independent i3 wire fixtures for the read-only Sway client."""

import os
import socket
import struct
import unittest
from unittest.mock import MagicMock, patch

from atowm_common import sway


class Reads(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(patch.dict(os.environ, SWAYSOCK="/run/test.sock"))
        self.start = self.enterContext(patch.object(sway.subprocess, "run"))
        channel = self.enterContext(patch.object(socket, "socket"))
        self.channel: MagicMock = channel.return_value.__enter__.return_value

    def reply(self, data: bytes) -> None:
        # Split the header and payload across reads and signal EOF at the end.
        def receive(view: memoryview) -> int:
            nonlocal data
            count = min(3, len(data), len(view))
            view[:count], data = data[:count], data[count:]
            return count

        self.channel.recv_into.side_effect = receive

    def test_fragmented_reads_and_discovery(self) -> None:
        self.reply(struct.pack("=6sII", b"i3-ipc", 8, 4) + b'{"id":1}')
        self.assertEqual(sway.query("get_tree"), {"id": 1})
        self.channel.connect.assert_called_once_with("/run/test.sock")
        self.channel.sendall.assert_called_once_with(struct.pack("=6sII", b"i3-ipc", 0, 4))
        self.reply(struct.pack("=6sII", b"i3-ipc", 2, 1) + b"[]")
        self.assertEqual(sway.query("get_workspaces"), [])
        self.start.assert_not_called()
        del os.environ["SWAYSOCK"]
        self.start.return_value.returncode = 0
        self.start.return_value.stdout = b"[]"
        self.assertEqual(sway.query("get_workspaces"), [])
        self.start.assert_called_once()

    def test_reject_bad_frames_without_retry(self) -> None:
        for frame in (
            b"i3",
            struct.pack("=6sII", b"i3-ipc", 9, 4) + b"{}",
            struct.pack("=6sII", b"i3-ipc", 2, 1) + b"{}",
            struct.pack("=6sII", b"bogus!", 2, 4) + b"{}",
            struct.pack("=6sII", b"i3-ipc", 2, 4) + b"[]",
            struct.pack("=6sII", b"i3-ipc", 2, 4) + b"xx",
            struct.pack("=6sII", b"i3-ipc", 2**32 - 1, 4),
        ):
            with self.subTest(frame=frame), self.assertRaises(ValueError):
                self.reply(frame)
                sway.query("get_tree")
        self.start.assert_not_called()

    def test_fragments_share_a_deadline(self) -> None:
        self.reply(struct.pack("=6sII", b"i3-ipc", 2, 4) + b"{}")
        with patch("atowm_common.sway.time.monotonic", side_effect=[0, 1, 2, 3]):
            with self.assertRaises(TimeoutError):
                sway.query("get_tree")
        self.assertEqual(self.channel.recv_into.call_count, 2)
