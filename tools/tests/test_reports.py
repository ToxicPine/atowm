import json
import os
import socket
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import atowm_tools as tools
from atowm_common.protocol import OutcomeUnknown


class Reports(unittest.TestCase):
    def test_workspace_socket(self) -> None:
        with tempfile.TemporaryDirectory() as root, socket.socket(socket.AF_UNIX) as server:
            path = os.path.join(root, "ctl")
            server.bind(path)
            server.listen()
            server.settimeout(4)
            with patch.dict(os.environ, ATOWM_SOCKET=path, ATOWM_TOKEN="local"):
                with ThreadPoolExecutor(max_workers=1) as worker:
                    sent = worker.submit(tools.title, "Review café\nchanges")
                    conn, _ = server.accept()
                    with conn, conn.makefile("rb") as reader:
                        self.assertEqual(
                            json.loads(reader.readline()),
                            {"op": "title", "value": "Review café\nchanges", "token": "local"},
                        )
                        conn.sendall(b'{"result":"Pinned"}\n')
                    self.assertEqual(sent.result(), "Pinned")
                    # An accepted command may have run before a disconnect.
                    lost = worker.submit(tools.title, "Next")
                    conn, _ = server.accept()
                    with conn, conn.makefile("rb") as reader:
                        self.assertTrue(reader.readline())
                    with self.assertRaises(OutcomeUnknown):
                        lost.result()

    def test_errors(self) -> None:
        with self.assertRaisesRegex(ValueError, "title"):
            tools.title(" ")
        with patch.dict(os.environ, {}, clear=True), self.assertRaisesRegex(ValueError, "atowm"):
            tools.status("working")
        with patch("atowm_tools._request", return_value=None), self.assertRaises(ValueError):
            tools.ack()

    def test_guest_can_report_during_the_first_attach(self) -> None:
        with (
            patch.dict(os.environ, ATOWM_SOCKET="/guest/reports", ATOWM_TOKEN="remote"),
            patch("atowm_tools.ipc.time.sleep") as wait,
            patch("socket.socket") as socket_type,
        ):
            client = socket_type.return_value.__enter__.return_value
            client.connect.side_effect = [FileNotFoundError(), FileNotFoundError(), None]
            with self.assertRaises(FileNotFoundError), patch.dict(os.environ, ATOWM_TOKEN="local"):
                tools.lock()
            wait.assert_not_called()
            # Retry the missing guest socket, never a submitted lock request.
            client.makefile.return_value.__enter__.return_value.readline.return_value = b""
            with self.assertRaises(OutcomeUnknown):
                tools.lock()
            wait.assert_called_once()
            client.sendall.assert_called_once()
