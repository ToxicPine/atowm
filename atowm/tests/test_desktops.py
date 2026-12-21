"""Deterministic main-context delivery of Sway replies and keyboard bindings."""

import threading
import unittest
from collections.abc import Callable
from queue import Queue
from unittest.mock import Mock, patch

from atowm.session import sway
from atowm.session.desktops import Desktops
from atowm.ui.bindings import GLib


class DesktopUpdates(unittest.TestCase):
    def setUp(self) -> None:
        self.main = threading.get_ident()
        self.deliver = Queue[Callable[[], None]]()

        def idle(callback: Callable[..., None], *args: object) -> None:
            self.deliver.put(lambda: callback(*args))

        self.enterContext(patch.object(GLib, "idle_add", idle))
        self.applied, self.action, self.report = Mock(), Mock(), Mock()
        self.model = Desktops(self.applied, self.action, self.report)
        self.addCleanup(self.model.stop)

    def finish(self) -> None:
        self.deliver.get(timeout=5)()

    def test_burst_followed_by_binding_waits_for_last_focus(self) -> None:
        calls: list[object] = []
        self.applied.side_effect = calls.append
        self.action.side_effect = calls.append

        def read(kind: str) -> list[sway.Node]:
            self.assertNotEqual(threading.get_ident(), self.main)
            return [sway.Node(id=query.call_count)]

        with patch.object(sway, "query", side_effect=read) as query:
            for _ in range(100):
                self.model.refresh()
            self.model.binding("close-workspace")
            self.finish()
            self.assertFalse(calls)
            self.finish()
            self.assertEqual(calls, [[{"id": 2}], "close-workspace"])
            self.assertEqual(query.call_count, 2)

    def test_explicit_readback_and_stop_supersede_older_reads(self) -> None:
        with patch.object(sway, "query", return_value=[{"id": 1}]):
            self.model.refresh()
            self.model.supersede()
            self.finish()
            self.model.refresh()
            self.model.stop()
            self.finish()
            self.applied.assert_not_called()

    def test_failure_never_replays_shortcut_against_later_focus(self) -> None:
        with (
            patch.object(sway, "query", side_effect=[TimeoutError("slow"), [{"id": 2}]]),
            patch.object(GLib, "timeout_add_seconds", return_value=3),
        ):
            self.model.refresh()
            self.model.binding("close-workspace")
            self.finish()
            self.report.assert_called_once()
            self.model.retry_read()
            self.finish()
            self.applied.assert_called_once_with([{"id": 2}])
            self.action.assert_not_called()
