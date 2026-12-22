import asyncio
import io
import json
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch

from atowm_codex.activity import Activity, Reporter
from atowm_codex.opencode import local_reports, remote_reports


def report(state: str, approval: bool = False) -> bytes:
    return (
        json.dumps(dict(session="ses_main", title="Test", state=state, approval=approval)).encode()
        + b"\n"
    )


class OpenCode(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.reporter = Reporter()
        self.enterContext(patch("atowm_codex.opencode.Reporter", return_value=self.reporter))
        self.enterContext(patch("atowm_codex.activity.Reporter.run", return_value=None))

    async def test_bad_local_report_does_not_end_the_session(self) -> None:
        data = report("working") + b"invalid\n{}\n" + report("complete")
        with patch("sys.stdin") as stdin:
            stdin.buffer = io.BytesIO(data)
            await local_reports()
        self.assertEqual(self.reporter.activity, Activity("complete"))

    async def test_expire_abandoned_session_and_restore_on_reconnect(self) -> None:
        folder = self.enterContext(tempfile.TemporaryDirectory(dir="/tmp"))
        path = folder + "/reports"
        listener = self.enterContext(socket.socket(socket.AF_UNIX))
        listener.bind(path)
        listener.listen()
        stop = threading.Event()
        self.enterContext(patch("atowm_codex.opencode.REPORT_TIMEOUT", 0.2))
        server = asyncio.create_task(remote_reports(listener, stop))

        async def send(line: bytes) -> bytes:
            reader, writer = await asyncio.open_unix_connection(path)
            try:
                writer.write(line)
                return await asyncio.wait_for(reader.readline(), 2)
            finally:
                writer.close()
                await writer.wait_closed()

        try:
            busy = report("working", True)
            self.assertEqual(await send(busy), b"ok\n")
            self.assertTrue(self.reporter.activity.attention)
            self.assertEqual(await send(b"{}\n"), b"")
            async with asyncio.timeout(2):
                while self.reporter.activity.state != "stopped":
                    await asyncio.sleep(0.01)
            self.assertFalse(self.reporter.activity.attention)
            self.assertEqual(await send(busy), b"ok\n")
            self.assertEqual(self.reporter.activity.state, "working")
            self.assertTrue(self.reporter.activity.attention)
            self.assertEqual(await send(report("complete")), b"ok\n")
            await asyncio.sleep(0.3)
            self.assertEqual(self.reporter.activity, Activity("complete"))
        finally:
            stop.set()
            await server
