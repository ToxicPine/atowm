import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from atowm_common.projects import DirectoryError
from atowm_remote.host import WayVNC, caption
from atowm_remote.server import application, handle

SESSION = "a" * 32


class Server(unittest.TestCase):
    def test_caption(self) -> None:
        self.assertEqual(caption([], "Editor"), "Editor")
        self.assertEqual(caption([{"focused": True, "name": "  a\nb  "}], "Editor"), "a b")
        title = caption([{"focused": True, "name": "é" * 150}], "Editor")
        self.assertEqual(title, "é" * 127)

    def test_server_restart_republishes_the_title_and_throttles_failures(self) -> None:
        with (
            tempfile.TemporaryDirectory() as directory,
            patch("atowm_remote.host.time.monotonic", return_value=10.0) as now,
            patch("atowm_remote.host.subprocess.Popen") as start,
            patch("atowm_remote.host.rename", side_effect=[False, True, True]) as rename,
        ):
            server = WayVNC(Path(directory), "Editor")
            start.return_value.poll.return_value = None
            server.sync("Notes")
            server.sync("Notes")
            server.sync("Notes")
            self.assertEqual(rename.call_count, 2)
            start.return_value.poll.return_value = 1
            server.sync("Notes")
            start.assert_called_once()
            now.return_value += 1
            server.sync("Notes")
            self.assertEqual(start.call_count, 2)
            self.assertEqual(rename.call_count, 3)
            rename.assert_called_with(Path(directory) / "control", "Notes")

    def test_reconnect_is_scoped_to_project_and_close_targets_one_leaf(self) -> None:
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, XDG_RUNTIME_DIR=folder):
            runtime = Path(folder)
            directory = runtime / f"atowm-vnc-{SESSION}"
            with self.assertRaises(ValueError):
                handle(dict(op="close", session="../other"))
            self.assertEqual(handle(dict(op="attach", session=SESSION)), dict(status="gone"))
            directory.mkdir()
            (directory / "app.json").write_text(json.dumps(dict(path="/x", desktop="a", name="A")))
            for i, invalid in enumerate(("bad json", "null", "{}", '{"path":"/x","name":false}')):
                other = runtime / f"atowm-vnc-{i:032x}"
                other.mkdir()
                (other / "app.json").write_text(invalid)
            with patch("atowm_remote.server.installed", return_value=[]) as installed:
                self.assertFalse(handle(dict(op="sessions", path="/elsewhere"))["sessions"])
                self.assertEqual(
                    handle(dict(op="sessions", path="/x"))["sessions"],
                    [dict(session=SESSION, desktop="a", name="A")],
                )
                installed.assert_not_called()
                with patch.object(Path, "glob", side_effect=AssertionError("Unexpected session scan")):
                    self.assertEqual(handle(dict(op="list", path=folder))["apps"], [])
                with self.assertRaises(ValueError):
                    application("a")
                installed.assert_called_with(False)
            tree = dict(nodes=[dict(pid=42, id=2), dict(pid=43, id=3, focused=True)])
            with (
                patch("atowm_common.sway.query", return_value=tree),
                patch("atowm_common.sway.command") as command,
            ):
                reply = handle(dict(op="close", session=SESSION))
                command.assert_called_once_with("[con_id=3] kill")
                self.assertEqual(reply, dict(status="ok", last_window=False))
                tree["nodes"].pop(0)
                self.assertEqual(
                    handle(dict(op="close", session=SESSION)), dict(status="ok", last_window=True)
                )

    def test_discovery_and_launch_check_the_directory_but_recovery_does_not(self) -> None:
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, XDG_RUNTIME_DIR=folder):
            path = Path(folder) / "project"
            for op in ("list", "start"):
                message = dict(op=op, path=str(path), desktop="editor", session=SESSION)
                with self.assertRaisesRegex(DirectoryError, "Directory not found"):
                    handle(message)
                path.touch()
                with self.assertRaisesRegex(DirectoryError, "Path is not a directory"):
                    handle(message)
                path.unlink()
                path.mkdir()
                with patch("os.access", return_value=False), self.assertRaisesRegex(
                    DirectoryError, "Directory access denied"
                ):
                    handle(message)
                path.rmdir()
            self.assertEqual(handle(dict(op="sessions", path=str(path)))["sessions"], [])

    def test_attachment_distinguishes_startup_from_a_missing_session(self) -> None:
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, XDG_RUNTIME_DIR=folder):
            directory = Path(folder) / f"atowm-vnc-{SESSION}"
            directory.mkdir()
            with patch("time.sleep"):
                self.assertEqual(handle(dict(op="attach", session=SESSION))["status"], "pending")
            directory.rmdir()
            self.assertEqual(handle(dict(op="attach", session=SESSION))["status"], "gone")

    def test_attach_offers_a_stable_session_socket_only_to_supporting_viewers(self) -> None:
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, XDG_RUNTIME_DIR=folder):
            directory = Path(folder) / f"atowm-vnc-{SESSION}"
            directory.mkdir()
            reports = directory / "reports"
            reports.touch()
            with patch("builtins.print") as output, patch("time.sleep", side_effect=TimeoutError):
                with self.assertRaises(TimeoutError):
                    handle(dict(op="attach", session=SESSION))
                output.assert_not_called()
                self.assertTrue(reports.exists())
                with self.assertRaises(TimeoutError):
                    handle(dict(op="attach", session=SESSION, reports="1"))
                self.assertFalse(reports.exists())
                self.assertEqual(
                    json.loads(output.call_args.args[0]), dict(status="reports", socket=str(reports))
                )
