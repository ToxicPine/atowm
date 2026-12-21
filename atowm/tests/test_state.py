"""Drive worker completions deterministically without GTK windows or hardware."""

import threading
import unittest
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from queue import Queue
from unittest.mock import Mock, patch

from atowm.reading import Absent, Checking, Failed, Ready, State
from atowm.status import displays, system
from atowm.status.capture import Source
from atowm.status.device import Device
from atowm.status.indicators import CaptureControl
from atowm.status.state import Radio
from atowm.status.system import RadioState
from atowm.status.targets import Inventory, Targets
from atowm.ui.bindings import GLib


class Readings(unittest.TestCase):
    def test_replay_dedup_and_detach_during_publication(self) -> None:
        state = State[int]()
        first, second = Mock(), Mock()
        state.subscribe(first)
        detach = state.subscribe(second)
        first.assert_called_once_with(Checking())
        first.side_effect = lambda _: detach()
        state.publish(Ready(0))
        state.publish(Ready(0))
        second.assert_called_once_with(Checking())
        self.assertEqual(first.call_count, 2)
        replay = Mock()
        state.subscribe(replay)
        replay.assert_called_once_with(Ready(0))

    def setUp(self) -> None:
        self.pool = self.enterContext(ThreadPoolExecutor(max_workers=1))
        self.report = Mock()
        self.completions = Queue[Callable[[], None]]()

        def idle(callback: Callable[..., None], *args: object) -> None:
            self.completions.put(lambda: callback(*args))

        self.enterContext(patch.object(GLib, "idle_add", idle))

    def finish(self) -> None:
        self.completions.get(timeout=5)()

    def test_failure_absence_recovery_and_coalesced_invalidation(self) -> None:
        read = Mock(side_effect=[TimeoutError(), None, 1, 2])
        device = Device[int](self.pool, self.report, "radio", read)
        device.refresh()
        self.assertIsInstance(device.current, Checking)
        self.finish()
        self.assertIsInstance(device.current, Failed)
        device.refresh()
        self.finish()
        self.assertIsInstance(device.current, Absent)
        for _ in range(100):
            device.refresh()
        self.finish()
        self.finish()
        self.assertEqual(read.call_count, 4)
        self.assertEqual(device.current, Ready(2))
        self.report.assert_not_called()

    def test_reopen_during_write_readback_and_stop(self) -> None:
        main = threading.get_ident()
        threads: list[int] = []

        def read() -> int:
            threads.append(threading.get_ident())
            return 1

        device = Device[int](self.pool, self.report, "volume", read)
        first, second = Mock(), Mock()
        detach = device.subscribe(first)
        device.refresh()
        device.submit(lambda: 2, 2)
        detach()
        device.subscribe(second)
        self.finish()
        second.assert_called_once_with(Ready(2, pending=True))
        self.assertNotIn(main, threads)
        self.finish()
        second.assert_called_with(Ready(2))
        self.assertEqual(first.call_count, 2)
        device.refresh()
        device.stop()
        self.finish()
        self.assertEqual(second.call_count, 2)
        self.assertEqual(device.current, Ready(2))

    def test_write_failure_without_view_is_reported_once_then_reconciled(self) -> None:
        device = Device[int](self.pool, self.report, "volume", lambda: 42)
        device.submit(Mock(side_effect=PermissionError()), 90)
        self.finish()
        self.finish()
        self.report.assert_called_once_with("Could not change volume", "Permission needed")
        self.assertEqual(device.current, Ready(42))

    def test_display_move_sleep_reconnect_and_discovery_failure(self) -> None:
        display = displays.Display("DP-1", "Studio", "DP-1", Path("/connector"), bus="7")
        group = Targets(self.pool, self.report)
        self.addCleanup(group.stop)

        def snapshot(x: int, powered: bool = True) -> Ready[Inventory]:
            output = displays.Output(display, (x, 0), powered)
            return Ready(Inventory((display,), outputs=(output,)))

        with patch.object(displays, "brightness", return_value=system.Level(43)) as read:
            group.publish(snapshot(0))
            self.finish()
            level = group.levels[display]
            self.assertEqual(level.current, Ready(system.Level(43)))
            group.publish(Failed("Sway unavailable"))
            group.publish(snapshot(-1920))
            self.assertIs(group.levels[display], level)
            group.publish(snapshot(-1920, False))
            self.finish()
            self.assertIsInstance(level.current, Failed)
            read.assert_called_once()
            group.publish(snapshot(-1920))
            self.finish()
            self.assertEqual(read.call_count, 2)
            group.publish(Absent("No displays"))
            self.assertTrue(level.stopped)
            group.publish(snapshot(0))
            self.finish()
            self.assertIsNot(group.levels[display], level)
            self.assertEqual(read.call_count, 3)

    def test_missing_microphone_and_unreadable_microphone(self) -> None:
        mic = CaptureControl(Source.MIC, self.pool, self.report)
        with patch("atowm.status.indicators.device_state", side_effect=TimeoutError()) as query:
            mic.no_input = True
            mic.refresh()
            self.finish()
            self.assertIsInstance(mic.current, Absent)
            query.assert_not_called()
            mic.no_input = False
            mic.refresh()
            self.finish()
            self.assertIsInstance(mic.current, Failed)
            self.assertFalse(mic.ready)

    def test_write_during_shared_radio_discovery_wins(self) -> None:
        operation = Mock(return_value=RadioState(True))
        radio = Radio(self.pool, self.report, "Wi-Fi", operation)
        radio.publish(Ready(RadioState(False)))
        shared = Future[system.NetworkDevices]()
        radio.observe_inventory(shared, lambda _: RadioState(False))
        radio.toggle(True)
        self.assertEqual(radio.current, Ready(RadioState(True), pending=True))
        shared.set_result(system.NetworkDevices({}, {}))
        self.finish()  # Dispatch detail lookup.
        self.finish()  # Discard pre-write result.
        self.assertEqual(radio.current, Ready(RadioState(True), pending=True))
        self.finish()
        operation.assert_called_once_with(True)
        self.assertEqual(radio.current, Ready(RadioState(True)))

    def test_new_radio_intent_cancels_delayed_confirmation(self) -> None:
        operation = Mock(return_value=RadioState(False))
        radio = Radio(self.pool, self.report, "Wi-Fi", operation)
        radio.refresh()
        self.finish()
        with (
            patch.object(GLib, "timeout_add", return_value=5),
            patch.object(GLib, "source_remove") as remove,
        ):
            radio.toggle(True)
            self.finish()
            self.assertEqual(radio.current, Ready(RadioState(True), pending=True))
            radio.toggle(False)
            remove.assert_called_once_with(5)
            self.finish()
        self.assertEqual(radio.current, Ready(RadioState(False)))
        self.report.assert_not_called()
