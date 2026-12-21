import io
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch

from atowm_common.projects import DirectoryError
from atowm_remote import receipts
from atowm_remote.__main__ import main
from atowm_remote.host import WayVNC, caption
from atowm_remote.server import answer, application, handle

SESSION = "a" * 32


class Server(unittest.TestCase):
    def test_protocol_replies_and_usage_errors_use_separate_streams(self) -> None:
        with (
            patch.object(sys, "argv", ["atowm-remote"]),
            patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"[]\n"))),
            patch.object(sys, "stdout", new_callable=io.StringIO) as stdout,
            patch.object(sys, "stderr", new_callable=io.StringIO) as stderr,
        ):
            main()
            self.assertEqual(
                stdout.getvalue(), '{"status": "error", "error": "Invalid remote request"}\n'
            )
            self.assertEqual(stderr.getvalue(), "")
            stdout.seek(0)
            stdout.truncate()
            sys.argv.append("--bad")
            with self.assertRaises(SystemExit) as error:
                main()
            self.assertEqual(error.exception.code, 2)
            self.assertEqual(stdout.getvalue(), "")
            self.assertEqual(stderr.getvalue(), '{"error": "unrecognized arguments: --bad"}\n')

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
                home = runtime / ("atowm-vnc-" + "b" * 32)
                home.mkdir()
                (home / "app.json").write_text(json.dumps(dict(path="", desktop="b", name="B")))
                self.assertEqual(
                    handle(dict(op="sessions", path=""))["sessions"],
                    [dict(session="b" * 32, desktop="b", name="B")],
                )
                windows = handle(dict(op="sessions", scope="device"))["sessions"]
                assert isinstance(windows, list)
                self.assertCountEqual(
                    windows,
                    [
                        dict(session=SESSION, desktop="a", name="A", path="/x"),
                        dict(session="b" * 32, desktop="b", name="B", path=""),
                    ],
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
                patch("atowm_common.sway.edit") as command,
            ):
                reply = handle(dict(op="close", session=SESSION))
                command.assert_called_once_with("[con_id=3] kill")
                self.assertEqual(reply, dict(status="ok", last_window=False))
                tree["nodes"].pop(0)
                self.assertEqual(
                    handle(dict(op="close", session=SESSION)), dict(status="ok", last_window=True)
                )

    def test_reconnect_omits_unchanged_catalogue_and_invalidates_every_field(self) -> None:
        rows = [
            dict(desktop=f"{i}.desktop", name=f"App {i}", detail="", search="", icon="a" * 32)
            for i in range(100)
        ]
        with patch("atowm_remote.server.catalogue", return_value=rows):
            first = handle(dict(op="list"))
            revision = str(first["revision"])
            rows.reverse()
            check = dict(op="list", revision=revision)
            same = handle(check)
            self.assertEqual(same, dict(status="ok", revision=revision))
            self.assertLess(len(json.dumps(same)), 80)
            for field in rows[0]:
                original = rows[0][field]
                rows[0][field] = "b" * 32
                self.assertIn("apps", handle(check), field)
                rows[0][field] = original
            rows.pop()
            self.assertIn("apps", handle(check))

    def test_only_launch_needs_the_project_directory(self) -> None:
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, XDG_RUNTIME_DIR=folder):
            path = Path(folder) / "project"
            with patch("atowm_remote.server.catalogue", return_value=[]) as scan:
                self.assertEqual(handle(dict(op="list"))["apps"], [])
                self.assertEqual(handle(dict(op="list", path=str(path)))["apps"], [])
                assert scan.call_count == 2
            message = dict(op="start", path=str(path), desktop="editor", session=SESSION)
            with self.assertRaisesRegex(DirectoryError, "Directory not found"):
                handle(message)
            path.touch()
            with self.assertRaisesRegex(DirectoryError, "Path is not a directory"):
                handle(message)
            path.unlink()
            path.mkdir()
            with (
                patch("os.access", return_value=False),
                self.assertRaisesRegex(DirectoryError, "Directory access denied"),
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


class Receipts(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict(os.environ, XDG_RUNTIME_DIR=tmp.name, XDG_STATE_HOME=tmp.name))
        self.directory = Path(tmp.name) / f"atowm-vnc-{SESSION}"
        self.directory.mkdir()
        self.close = dict(op="close", key="b" * 32, session=SESSION)

    def test_duplicate_close_never_retargets_and_survives_display_cleanup(self) -> None:
        window = dict(pid=15, id=5, focused=True)
        with (
            patch("atowm_common.sway.query", return_value=window) as query,
            patch("atowm_common.sway.edit") as command,
        ):
            reply = handle(self.close)
            self.assertEqual(reply, {"status": "ok", "last_window": True})
            window["id"] = 6
            self.assertEqual(handle(self.close), reply)
            self.directory.rmdir()
            self.assertEqual(handle(self.close), reply)
            command.assert_called_once_with("[con_id=5] kill")
            query.assert_called_once()
        check = dict(session=SESSION, key=self.close["key"], check="close")
        self.assertEqual(handle(dict(check, op="attach")), dict(status="gone", receipt=reply))
        self.assertEqual(handle(dict(check, op="receipt"))["receipt"], reply)
        self.assertEqual(
            handle(dict(check, op="receipt", session="c" * 32))["receipt"], dict(status="unknown")
        )

    def test_launch_is_committed_before_the_stream_changes_hands(self) -> None:
        launch = dict(op="start", session=SESSION, key=SESSION, desktop="a", path="/project")

        def handoff(directory: Path, message: dict[str, str]) -> dict[str, str]:
            self.assertEqual(receipts.lookup(SESSION, "start", SESSION), {"status": "ok"})
            return {"status": "pending"}

        with (
            patch("atowm_remote.server.start") as start,
            patch("atowm_remote.server.attach", side_effect=handoff) as attach,
        ):
            self.assertEqual(handle(dict(launch, attach="1", reports="1")), {"status": "pending"})
            self.assertEqual(handle(launch), {"status": "ok"})
            self.assertEqual(handle(dict(launch, attach="1")), {"status": "pending"})
            start.assert_called_once()
            self.assertEqual(attach.call_count, 2)

    def test_concurrent_launch_claim_is_visible_and_bound_to_the_payload(self) -> None:
        message = dict(op="start", session=SESSION, key=SESSION, desktop="a", path="/project")
        entered, release = Event(), Event()

        def launch(*_: object) -> None:
            entered.set()
            self.assertTrue(release.wait(5))

        with (
            patch("atowm_remote.server.start", side_effect=launch) as start,
            ThreadPoolExecutor(1) as pool,
        ):
            first = pool.submit(handle, message)
            try:
                self.assertTrue(entered.wait(5))
                self.assertEqual(handle(message), dict(status="pending"))
                with self.assertRaisesRegex(ValueError, "different arguments"):
                    handle(dict(message, path="/elsewhere"))
            finally:
                release.set()
            self.assertEqual(first.result(), dict(status="ok"))
            self.assertEqual(handle(message), first.result())
            start.assert_called_once()

    def test_close_requires_one_sway_acknowledgement_and_never_repeats_an_uncertain_edit(self) -> None:
        window = dict(pid=15, id=5, focused=True)
        for index, (response, expected) in enumerate(
            (
                ([], {"status": "unknown"}),
                (ValueError("Lost IPC reply"), {"status": "unknown"}),
                ([{"success": False, "error": "No match"}], {"status": "error", "error": "No match"}),
                ([{"success": True}], {"status": "ok", "last_window": True}),
            )
        ):
            message = dict(self.close, key=f"{index:032x}")
            with (
                self.subTest(response=response),
                patch("atowm_common.sway.query", side_effect=[window, response]) as query,
            ):
                self.assertEqual(handle(message), expected)
                self.assertEqual(handle(message), expected)
                self.assertEqual(query.call_count, 2)

    def test_crash_is_unknown_and_refusals_are_stable(self) -> None:
        with patch("atowm_remote.server.mutate", side_effect=SystemExit) as action:
            with self.assertRaises(SystemExit):
                handle(self.close)
            with patch("time.time", return_value=time.time() + 60):
                self.assertEqual(handle(self.close), dict(status="unknown"))
            action.assert_called_once()
        message = dict(self.close, key="e" * 32)
        with patch("atowm_remote.server.mutate", side_effect=ValueError("No focused window")) as action:
            self.assertEqual(handle(message), dict(status="error", error="No focused window"))
            self.assertEqual(handle(message), dict(status="error", error="No focused window"))
            action.assert_called_once()
        with self.assertRaisesRegex(ValueError, "Invalid request"):
            handle(dict(message, key="invalid"))

    def test_receipt_storage_failure_before_and_after_dispatch(self) -> None:
        accepted = dict(status="ok", last_window=True)
        with patch("atowm_remote.server.mutate", return_value=accepted) as action:
            with patch("sqlite3.connect", side_effect=sqlite3.OperationalError("Read-only")):
                reply = answer(lambda: handle(self.close))
                self.assertEqual(reply["status"], "error")
                action.assert_not_called()

            # Fail only the second write, after the command was accepted.
            with receipts.database() as db:
                db.execute("""CREATE TRIGGER fail_update BEFORE UPDATE ON receipts
                              BEGIN SELECT RAISE(ABORT, 'Disk full'); END""")
            with self.assertLogs(level="ERROR"):
                self.assertEqual(handle(self.close), accepted)
            self.assertEqual(handle(self.close), dict(status="pending"))
            action.assert_called_once()

    def test_busy_receipt_store_does_not_mean_the_outcome_is_unknown(self) -> None:
        busy = sqlite3.OperationalError("Database busy")
        busy.sqlite_errorcode = sqlite3.SQLITE_BUSY
        check = dict(op="receipt", session=SESSION, key=SESSION, check="close")
        with patch("sqlite3.connect", side_effect=busy):
            self.assertEqual(handle(check)["receipt"], dict(status="pending"))

    def test_pruning_retains_recent_results(self) -> None:
        self.directory.rmdir()
        with patch.object(receipts, "MAX_RESULTS", 2), patch("time.time", return_value=100) as now:
            for n in range(3):
                now.return_value += 60
                handle(dict(self.close, key=f"{n:032x}"))
                if n == 1:
                    with patch("atowm_remote.server.mutate") as mutate:
                        self.assertEqual(handle(dict(self.close, key="0" * 32)), dict(status="gone"))
                        mutate.assert_not_called()
            self.assertEqual(receipts.lookup(SESSION, "close", "0" * 32), dict(status="unknown"))
            self.assertEqual(receipts.lookup(SESSION, "close", f"{1:032x}"), dict(status="gone"))
            now.return_value += receipts.WEEK + 1
            handle(self.close)
            self.assertEqual(receipts.lookup(SESSION, "close", f"{2:032x}"), dict(status="unknown"))
