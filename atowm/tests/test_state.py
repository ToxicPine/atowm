"""Drive worker completions deterministically without GTK windows or hardware."""

import json
import subprocess
import threading
import unittest
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from queue import Queue
from unittest.mock import Mock, call, patch

from atowm.reading import Absent, Checking, Failed, Ready, State
from atowm.status import displays, network, power
from atowm.status.capture import Source, changes
from atowm.status.device import Device, Level, error_detail
from atowm.status.indicators import CaptureControl
from atowm.status.radios import NetworkDevices, Radio, RadioState
from atowm.status.state import SystemState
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

    def test_errors_do_not_expose_commands(self) -> None:
        self.assertIn("too long", error_detail(subprocess.TimeoutExpired("wpctl", 2)))
        self.assertNotIn("wpctl", error_detail(subprocess.CalledProcessError(1, "wpctl")))
        self.assertEqual(
            error_detail(subprocess.CalledProcessError(1, "wpctl", stderr="Denied\n")), "Denied"
        )
        self.assertNotIn("GDBus", error_detail(GLib.Error("GDBus.Error: denied")))

    def test_display_move_sleep_reconnect_and_discovery_failure(self) -> None:
        display = displays.Display("DP-1", "Studio", "DP-1", Path("/connector"), bus="7")
        group = Targets(self.pool, self.report)
        self.addCleanup(group.stop)

        def snapshot(x: int, powered: bool = True) -> Ready[Inventory]:
            output = displays.Output(display, (x, 0), powered)
            return Ready(Inventory((display,), outputs=(output,)))

        with patch.object(displays, "brightness", return_value=Level(43)) as read:
            group.publish(snapshot(0))
            self.finish()
            level = group.levels[display]
            self.assertEqual(level.current, Ready(Level(43)))
            group.publish(Failed("Sway unavailable"))
            group.publish(snapshot(-1920))
            self.assertIs(group.levels[display], level)
            group.publish(snapshot(-1920, False))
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

    def test_bad_connector_retains_queue_without_affecting_neighbours(self) -> None:
        group = Targets(self.pool, self.report)
        self.addCleanup(group.stop)
        a = displays.Display("DP-1", "A", "DP-1", Path("/a"), bus="1")
        b = displays.Display("DP-2", "B", "DP-2", Path("/b"), bus="2")
        second = displays.Output(b, (100, 0))
        first = displays.Output(a, (0, 0))
        unknown = displays.Display("DP-1", "A", "DP-1")
        failed = displays.Output(unknown, (0, 0), issue="EDID unavailable")
        with (
            patch.object(
                displays, "discover", side_effect=[(first, second), (failed, second), (first, second)]
            ),
            patch.object(displays, "brightness", return_value=Level(42)) as read,
        ):
            group.refresh()
            self.finish()
            self.finish()
            self.finish()
            old = group.levels[a]
            group.refresh()
            self.finish()
            self.assertIs(group.levels[a], old)
            self.assertEqual(old.current, Failed("EDID unavailable"))
            self.assertEqual(group.levels[b].current, Ready(Level(42)))
            old.adjust(75)
            self.assertEqual(read.call_count, 2)
            group.refresh()
            self.finish()
            self.finish()
            self.assertIs(group.levels[a], old)
            self.assertEqual(old.current, Ready(Level(42)))
            self.assertEqual(read.call_count, 3)
            self.report.assert_not_called()

    def test_unavailable_privacy_control_reports_only_on_explicit_toggle(self) -> None:
        query = Mock(side_effect=ValueError("Camera service failed"))
        camera = CaptureControl(Source.CAMERA, self.pool, self.report, query)
        camera.refresh()
        self.finish()
        self.assertIsNone(camera.enabled)
        self.assertFalse(camera.ready)
        self.report.assert_not_called()
        camera.toggle()
        self.report.assert_called_once_with("Could not change camera", "Camera service failed")
        query.assert_called_once_with(None)

    def test_last_microphone_removed_and_pipewire_disconnected(self) -> None:
        query = Mock(return_value=True)
        mic = CaptureControl(Source.MIC, self.pool, self.report, query)
        model = Mock(stopped=False, controls={Source.MIC: mic}, snapshot=None, capture=State())
        model.schedule.side_effect = lambda *callbacks: [callback() for callback in callbacks]
        node = {
            "id": 43,
            "type": "PipeWire:Interface:Node",
            "info": {"props": {"media.class": "Audio/Source/Virtual"}},
        }
        metadata = {
            "id": 37,
            "type": "PipeWire:Interface:Metadata",
            "props": {"metadata.name": "default"},
        }
        default = {"key": "default.audio.source", "value": {"name": "test-mic"}}
        batches = [
            [node, {**metadata, "metadata": [default]}],
            [{"id": 43, "info": None}],
            [{**metadata, "metadata": []}],
            [node, {**metadata, "metadata": [default]}],
        ]
        stream = "\n".join(json.dumps(b, indent=2) for b in batches)
        present, unplugged, cleared, restored = changes(stream.splitlines(keepends=True), 0)
        for snapshot, expected in (
            (present, Ready(True)),
            (unplugged, Absent("No microphone")),
            (cleared, Absent("No microphone")),
            (restored, Ready(True)),
        ):
            SystemState.media(model, snapshot)
            self.finish()
            self.assertEqual(mic.current, expected)
        self.assertEqual(query.call_count, 2)
        query.side_effect = TimeoutError()
        SystemState.media(model, None)
        self.finish()
        self.assertIsInstance(mic.current, Failed)
        self.assertFalse(mic.ready)

    def test_unmanaged_route_and_missing_signal_strength_are_sampled(self) -> None:
        model = Mock()
        model.light.levels = {}
        for label, interface in (("Wi-Fi", "wlan0"), ("wg0", "wg0")):
            model.link.current = Ready((network.Link(label), interface, "192.0.2.42"))
            SystemState.sample(model)
            model.schedule.assert_called_once_with(model.link.refresh)
            model.schedule.reset_mock()

    def test_profile_selection_validates_modes_and_only_activates_once(self) -> None:
        modes = ("balanced", "power-saver")
        initial, changed = power.Profiles(modes[0], modes), power.Profiles(modes[1], modes)
        device = power.PowerProfiles(self.pool, self.report)
        with (
            patch.object(power, "read_profiles", side_effect=[initial, changed, changed]) as read,
            patch.object(power, "call") as write,
        ):
            device.refresh()
            self.finish()
            device.select("missing")
            device.select(initial.active)
            self.assertFalse(device.running)
            device.select(changed.active)
            self.assertEqual(device.current, Ready(changed, pending=True))
            self.finish()
            self.assertEqual(device.current, Ready(changed))
            device.refresh()
            self.finish()
            write.assert_called_once()
            self.assertEqual(read.call_args_list, [call(activate=True), call(), call()])

    def test_confirmation_deadline_rechecks_without_repeating_the_write(self) -> None:
        operation = Mock(return_value=RadioState(False))
        radio = Radio(self.pool, self.report, "Wi-Fi", operation)
        radio.publish(Ready(RadioState(False)))
        with (
            patch("atowm.status.device.time.monotonic", return_value=1.0) as now,
            patch.object(GLib, "timeout_add", return_value=7) as timer,
        ):
            radio.toggle(True)
            self.finish()
            self.assertEqual(radio.current, Ready(RadioState(True), pending=True))
            now.return_value = 7.0
            _, callback, *args = timer.call_args.args
            callback(*args)
            self.finish()
            self.assertEqual(radio.current, Ready(RadioState(False)))
            self.finish()  # Reconciliation after rejection.
            self.assertEqual(operation.call_args_list, [call(True), call(None), call(None)])
            self.report.assert_called_once()
            timer.assert_called_once()
            self.assertFalse(radio.running)

    def test_stop_cancels_scheduled_confirmation(self) -> None:
        operation = Mock(return_value=RadioState(False))
        radio = Radio(self.pool, self.report, "Wi-Fi", operation)
        radio.publish(Ready(RadioState(False)))
        with (
            patch.object(GLib, "timeout_add", return_value=7),
            patch.object(GLib, "source_remove") as remove,
        ):
            radio.toggle(True)
            self.finish()
            radio.stop()
            remove.assert_called_once_with(7)
        operation.assert_called_once_with(True)
        self.report.assert_not_called()

    def test_write_during_shared_radio_discovery_wins(self) -> None:
        operation = Mock(return_value=RadioState(True))
        radio = Radio(self.pool, self.report, "Wi-Fi", operation)
        radio.publish(Ready(RadioState(False)))
        shared = Future[NetworkDevices]()
        radio.refresh_from(shared, lambda _: RadioState(False))
        radio.toggle(True)
        self.assertEqual(radio.current, Ready(RadioState(True), pending=True))
        shared.set_result(NetworkDevices({}, {}))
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
