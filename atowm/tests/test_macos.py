import json
import unittest
from unittest.mock import patch

from atowm.reading import Absent, Failed, Ready
from atowm.session import sway
from atowm.status import macos
from atowm.status.battery import Battery
from atowm.status.capture import Sink, Source


def state(**changes: object) -> dict[str, object]:
    speakers = {"id": 74, "name": "Speakers", "detail": "Built-in", "percent": 40, "muted": False}
    return {
        "battery": None,
        "network": None,
        "wifi": None,
        "outputs": [speakers],
        "output": 74,
        "input": None,
        "camera": False,
        **changes,
    }


class Launch(unittest.TestCase):
    def test_an_open_application_is_found_where_it_was_last_used(self) -> None:
        def window(ident: int, app_id: str) -> sway.Node:
            return {"id": ident, "type": "con", "app_id": app_id, "nodes": [], "floating_nodes": []}

        here = sway.Node(
            id=2, type="workspace", nodes=[window(3, "notes"), window(4, "foot")], focus=[4, 3]
        )
        there = sway.Node(
            id=5, type="workspace", nodes=[window(6, "notes"), window(7, "notes")], focus=[7, 6]
        )
        root = sway.Node(id=1, type="root", nodes=[there, here], focus=[2, 5])
        for app_id, expected in (("notes", 3), ("foot", 4), ("mail", None)):
            with self.subTest(app_id):
                found = sway.latest(app_id, root)
                self.assertEqual(found and found["id"], expected)


class Status(unittest.TestCase):
    def monitor(self) -> macos.Monitor:
        monitor = macos.Monitor.__new__(macos.Monitor)
        monitor.generation = 0
        return monitor

    def test_stream_invalidates_routes_and_expires_with_the_process(self) -> None:
        source = {"id": 81, "muted": None, "running": True}
        lines = [json.dumps(s) for s in (state(), state(output=90), state(output=90, input=source))]
        battery = macos.BatteryState()
        stream = self.monitor().parse(lines)
        first = next(stream)
        self.assertEqual(first.sinks, (Sink(74, 74, "Speakers", "Built-in"),))
        battery.refresh()
        self.assertEqual(battery.current, Absent("No battery"))
        rest = list(stream)
        self.assertEqual([s.routing_revision for s in (first, *rest)], [0, 1, 2])
        self.assertEqual(rest[-1].sources, {Source.MIC})
        # A dead helper must not leave its last readings looking current.
        battery.refresh()
        self.assertIsInstance(battery.current, Failed)
        with self.assertRaises(ValueError):
            macos.connection()

    def test_readings_without_a_value_are_not_guessed(self) -> None:
        display = {"id": 5, "name": "LG", "detail": "HDMI", "percent": None, "muted": None}
        charging = {"percent": 80, "state": "charging", "low": False}
        wifi = {"enabled": True, "connected": True, "name": ""}
        current = state(outputs=[display], battery=charging, wifi=wifi)
        with patch.object(macos, "latest", current):
            with self.assertRaisesRegex(ValueError, "No volume control"):
                macos.volume(Sink(5, 5, "LG", "HDMI"))
            with self.assertRaisesRegex(ValueError, "disconnected"):
                macos.volume(Sink(6, 6, "Gone", ""))
            battery = macos.BatteryState()
            battery.refresh()
            self.assertEqual(battery.current, Ready(Battery(80, 1, 1)))
            self.assertIsNone(macos.microphone())
            network = macos.wireless()
            assert network
            self.assertEqual(network.detail, "Connected")


if __name__ == "__main__":
    unittest.main()
