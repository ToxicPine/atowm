import io
import json
import os
import socket
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import atowm_tools as tools
from atowm_common.protocol import OutcomeUnknown
from atowm_tools.cli import main


class Reports(unittest.TestCase):
    def test_shell_commands(self) -> None:
        for op, args in (
            ("title", ["Review #23"]),
            ("title", ["--", "--help"]),
            ("attention", ["Ready?"]),
            ("attention", ["--", "-urgent"]),
            ("attention", []),
            ("ack", []),
            *((state, []) for state in tools.RUN_ACTIONS),
        ):
            with self.subTest(op=op), patch.object(sys, "argv", ["atowmctl", op, *args]):
                with patch("atowm_tools._request", return_value="Active") as send:
                    main()
                    send.assert_called_once_with(
                        {"op": op, "value": args[-1] if args else ""}, timeout=3
                    )

    def test_remember_preserves_remote_argv_and_directory(self) -> None:
        argv = ["agent", "--", "id with spaces", ""]
        with (
            patch.object(sys, "argv", ["atowmctl", "remember", "--title", "Review", "--", *argv]),
            patch.dict(os.environ, ATOWM_TOKEN="remote"),
            patch("atowm_tools.cli.request") as send,
        ):
            main()
            send.assert_called_once_with(
                {"op": "remember", "title": "Review", "cwd": os.getcwd(), "command": argv}, timeout=3
            )

    def test_controller_commands(self) -> None:
        for op in ("lock", "unlock", "refresh-apps"):
            with (
                self.subTest(op=op),
                patch.object(sys, "argv", ["atowmctl", op]),
                patch.object(sys, "stdout", new_callable=io.StringIO) as stdout,
                patch.object(sys, "stderr", new_callable=io.StringIO) as stderr,
                patch("atowm_tools._request") as send,
            ):
                main()
                send.assert_called_once_with({"op": op}, timeout=3)
                self.assertEqual((stdout.getvalue(), stderr.getvalue()), ("", ""))
                send.side_effect = ValueError("Already held\nby another app")
                with self.assertRaises(SystemExit) as error:
                    main()
                self.assertEqual(error.exception.code, 1)
                self.assertEqual(stdout.getvalue(), "")
                self.assertEqual(len(stderr.getvalue().splitlines()), 1)
                self.assertEqual(json.loads(stderr.getvalue()), {"error": str(send.side_effect)})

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
