"""Independent i3 wire fixtures for the Sway client."""

import socket
import struct
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from atowm_common import sway
from atowm_common.protocol import OutcomeUnknown


class Requests(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(patch.object(sway, "_socket", "/run/test.sock"))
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

    def test_fragmented_reads(self) -> None:
        self.reply(struct.pack("=6sII", b"i3-ipc", 8, 4) + b'{"id":1}')
        self.assertEqual(sway.query("get_tree"), {"id": 1})
        self.channel.connect.assert_called_once_with("/run/test.sock")
        self.channel.sendall.assert_called_once_with(struct.pack("=6sII", b"i3-ipc", 0, 4))
        self.reply(struct.pack("=6sII", b"i3-ipc", 2, 1) + b"[]")
        self.assertEqual(sway.query("get_workspaces"), [])

    def test_command_framing_and_rejection(self) -> None:
        command = 'workspace "開発"; focus left'
        payload = command.encode()
        response = b'[{"success":true},{"success":false,"error":"no target"}]'
        self.reply(struct.pack("=6sII", b"i3-ipc", len(response), 0) + response)
        with self.assertRaisesRegex(ValueError, "no target"):
            sway.command(command)
        self.channel.sendall.assert_called_once_with(
            struct.pack("=6sII", b"i3-ipc", len(payload), 0) + payload
        )

    def test_lost_or_ambiguous_edits_are_never_replayed(self) -> None:
        for response in (b"", b"[]", b'[{"success":1}]', b'[{"success":true},{"success":true}]'):
            self.channel.sendall.reset_mock()
            self.reply(struct.pack("=6sII", b"i3-ipc", len(response), 0) + response)
            with self.subTest(response=response), self.assertRaises(OutcomeUnknown):
                sway.edit("move left")
            self.channel.sendall.assert_called_once()

    def test_busy_socket_retries_only_before_sending(self) -> None:
        self.channel.connect.side_effect = [BlockingIOError(), None]
        response = b'[{"success":true}]'
        self.reply(struct.pack("=6sII", b"i3-ipc", len(response), 0) + response)
        with patch.object(sway.time, "sleep"):
            sway.edit("move left")
        self.assertEqual(self.channel.connect.call_count, 2)
        self.channel.sendall.assert_called_once()

    def test_connect_deadline_is_a_definite_failure(self) -> None:
        self.channel.connect.side_effect = BlockingIOError()
        with patch.object(sway.time, "monotonic", side_effect=[0, 0, 3]):
            with self.assertRaisesRegex(OSError, "timed out"):
                sway.edit("move left")
        self.channel.sendall.assert_not_called()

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

    def test_fragments_share_a_deadline(self) -> None:
        self.reply(struct.pack("=6sII", b"i3-ipc", 2, 4) + b"{}")
        with patch("atowm_common.sway.time.monotonic", side_effect=[0, 0, 0, 1, 2, 3]):
            with self.assertRaises(TimeoutError):
                sway.query("get_tree")
        self.assertEqual(self.channel.recv_into.call_count, 2)


class Events(unittest.TestCase):
    def test_stream_stays_open_until_closed_from_another_thread(self) -> None:
        def frame(kind: int, body: bytes) -> bytes:
            return struct.pack("=6sII", b"i3-ipc", len(body), kind) + body

        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "sway"
        listener = self.enterContext(socket.socket(socket.AF_UNIX))
        listener.settimeout(5)
        listener.bind(str(path))
        listener.listen()
        self.enterContext(patch.object(sway, "_socket", str(path)))
        requests: list[bytes] = []

        def serve() -> None:
            client, _ = listener.accept()
            with client:
                requests.append(client.recv(4096))
                # An event can share a packet with the acknowledgement.
                client.sendall(frame(2, b'{"success": true}') + frame(1 << 31 | 7, b'{"first": true}'))
                client.settimeout(5)
                client.recv(1)

        server = threading.Thread(target=serve)
        server.start()
        with sway.Subscription("tick") as stream:
            events = iter(stream)
            self.assertEqual(next(events), {"first": True})
            timer = threading.Timer(0.05, stream.close)
            timer.start()
            with self.assertRaisesRegex(ValueError, "Truncated"):
                next(events)
            timer.join()
        server.join()
        self.assertEqual(requests, [frame(2, b'["tick"]')])
