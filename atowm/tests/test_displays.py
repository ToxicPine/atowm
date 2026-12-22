"""Synthetic sysfs trees cover multi-GPU and hotplug cases without touching hardware."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch

from atowm.status import displays
from atowm.status.device import Level


class Displays(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.drm = self.root / "drm"
        self.light = self.root / "backlight"
        self.drm.mkdir()
        self.light.mkdir()
        self.enterContext(patch.object(displays, "DRM", self.drm))
        self.enterContext(patch.object(displays, "BACKLIGHT", self.light))

    def connector(self, name: str, serial: int) -> Path:
        path = self.drm / name
        path.mkdir()
        (path / "status").write_text("connected\n")
        (path / "edid").write_bytes(bytes(12) + serial.to_bytes(4, "little") + bytes(112))
        return path

    def test_panel_on_second_gpu_with_two_providers(self) -> None:
        path = self.connector("card2-eDP-1", 1)
        for name in ("intel_backlight", "acpi_video0"):
            (path / name).mkdir()
            (self.light / name).symlink_to(path / name)
        self.assertEqual(displays.backlight(path), "")
        (self.light / "acpi_video0").unlink()
        self.assertEqual(displays.backlight(path), "intel_backlight")
        data = [
            {
                "name": "eDP-1",
                "make": "Panel",
                "model": "LCD",
                "serial": "0x00000001",
                "active": True,
                "rect": {"x": -1920, "y": 0},
            },
            {"name": "DP-1", "active": False},
        ]
        with patch.object(displays.sway, "query", return_value=data):
            (output,) = displays.discover()
        self.assertEqual(output.origin, (-1920, 0))
        panel = output.display
        (path / "intel_backlight" / "max_brightness").write_text("16")
        (path / "intel_backlight" / "brightness").write_text("12")
        with patch.object(displays, "run", side_effect=AssertionError("spawned a passive reader")):
            self.assertEqual(displays.brightness(panel), Level(75, maximum=16))
        with patch.object(displays, "set_backlight", return_value=Level(50)) as adjust:
            self.assertEqual(displays.brightness(panel, 50), Level(50))
            adjust.assert_called_once_with("intel_backlight", 50)

    def test_unreadable_edid_only_disables_that_output(self) -> None:
        broken = self.connector("card0-DP-1", 1)
        healthy = self.connector("card0-DP-2", 2)
        (broken / "edid").unlink()
        data = [{"name": f"DP-{i}", "active": True, "rect": {"x": i * 100, "y": 0}} for i in (1, 2)]
        with patch.object(displays.sway, "query", return_value=data):
            failed, ready = displays.discover()
        self.assertIn("DP-1", failed.issue)
        self.assertIsNone(failed.display.connector)
        self.assertEqual(ready.display.connector, healthy)
        self.assertFalse(ready.issue)

    def test_duplicate_connectors_require_identity(self) -> None:
        self.connector("card0-DP-1", 12)
        path = self.connector("card1-DP-1", 42180)
        self.assertIsNone(displays.match_output("DP-1", "Unknown"))
        for serial in ("0x0000A4C4", "42180"):
            self.assertEqual(displays.match_output("DP-1", serial), (path, (path / "edid").read_bytes()))
        self.assertIsNone(displays.match_output("DP-1", "99"))
        self.assertIsNone(displays.match_output("WL-1", "Unknown"))

    def test_serial_descriptor_and_absent_numeric_serial(self) -> None:
        edid = bytearray(128)
        self.assertFalse(displays.serials(bytes(edid)))
        edid[54:72] = b"\0\0\0\xff\0Studio-27\n   "
        self.assertEqual(displays.serials(bytes(edid)), {"Studio-27"})

    def test_gpu_and_platform_backlights_require_one_panel(self) -> None:
        path = self.connector("card1-eDP-1", 1)
        gpu = self.drm / "card1" / "device" / "native"
        gpu.mkdir(parents=True)
        (self.light / "native").symlink_to(gpu)
        self.assertEqual(displays.backlight(path), "native")
        (self.light / "native").unlink()
        platform = self.root / "devices" / "platform" / "backlight"
        platform.mkdir(parents=True)
        (self.light / "panel").symlink_to(platform)
        self.assertEqual(displays.backlight(path), "panel")
        self.connector("card0-DSI-1", 2)
        self.assertEqual(displays.backlight(path), "")

    def test_ddc_requires_unique_adapter(self) -> None:
        path = self.connector("card1-DP-1", 7)
        (path / "i2c-4").mkdir()
        self.assertEqual(displays.ddc_bus(path), "4")
        (path / "i2c-8").mkdir()
        self.assertEqual(displays.ddc_bus(path), "")

    def external(self) -> displays.Display:
        path = self.connector("card2-HDMI-A-1", 42)
        bus = self.root / "i2c-97"
        bus.mkdir()
        (path / "ddc").symlink_to(bus)
        return displays.Display(
            "HDMI-A-1",
            "Panel",
            "HDMI-A-1",
            path,
            (path / "edid").read_bytes(),
            bus=displays.ddc_bus(path),
        )

    def test_ddc_uses_connector_bus_and_monitor_range(self) -> None:
        display = self.external()
        args = ("ddcutil", "--bus", "97", "--terse")
        get = call(*args, "getvcp", "10")
        with patch.object(
            displays, "run", side_effect=["VCP 10 C 30 200", "", "VCP 10 C 99 200"]
        ) as run:
            self.assertEqual(displays.brightness(display, 50), Level(50, maximum=200))
            self.assertEqual(
                run.call_args_list, [get, call(*args, "--noverify", "setvcp", "10", "100"), get]
            )

    def test_ddc_reuses_range_but_checks_the_result(self) -> None:
        display = self.external()
        with patch.object(displays, "run", side_effect=["", "VCP 10 C 60 200"]) as run:
            self.assertEqual(displays.brightness(display, 30, maximum=200), Level(30, maximum=200))
            self.assertEqual(run.call_count, 2)
            self.assertEqual(run.call_args_list[0].args[-3:], ("setvcp", "10", "60"))
            self.assertEqual(run.call_args_list[1].args[-2:], ("getvcp", "10"))

    def test_swap_during_probe_cancels_write(self) -> None:
        display = self.external()

        def swap(*args: str) -> str:
            (self.drm / "card2-HDMI-A-1" / "edid").write_bytes(b"another display")
            return "VCP 10 C 100 255"

        with patch.object(displays, "run", side_effect=swap) as run:
            with self.assertRaises(ValueError):
                displays.brightness(display, 35)
            self.assertEqual(run.call_count, 1)
            with self.assertRaises(ValueError):
                displays.brightness(display, 40)
            self.assertEqual(run.call_count, 1)

    def test_ddc_rejects_an_ignored_write(self) -> None:
        with patch.object(displays, "run", side_effect=["VCP 10 C 80 100", "", "VCP 10 C 80 100"]):
            with self.assertRaisesRegex(ValueError, "did not confirm"):
                displays.brightness(self.external(), 30)

    def test_backlight_write_is_confirmed(self) -> None:
        with patch.object(displays, "run", return_value="display,backlight,1,2%,50") as run:
            self.assertEqual(displays.set_backlight("intel_backlight", 0), Level(2, maximum=50))
            args = (
                "brightnessctl",
                "--class=backlight",
                "--device=intel_backlight",
                "--machine-readable",
            )
            self.assertEqual(run.call_args_list, [call(*args, "set", "1%"), call(*args, "info")])
        with patch.object(displays, "run", return_value="display,backlight,180,90%,200"):
            with self.assertRaises(ValueError):
                displays.set_backlight("display", 30)
