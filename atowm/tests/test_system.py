import subprocess
import unittest
from unittest.mock import call, patch

from atowm.status import system
from atowm.status.capture import Sink
from atowm.status.device import error_detail
from atowm.ui.bindings import GLib


class SystemControls(unittest.TestCase):
    def test_volume_and_mute_are_independent(self) -> None:
        sink = Sink(12, 54, "Headphones", "Bluetooth")
        with patch.object(system, "run", return_value="Volume: 0.37 [MUTED]") as run:
            self.assertEqual(system.volume(sink, 37), system.Level(37, True))
            self.assertEqual(
                run.call_args_list,
                [
                    call("wpctl", "set-volume", "12", "37%"),
                    call("wpctl", "get-volume", "12"),
                ],
            )
            run.reset_mock()
            run.return_value = "Volume: 0.37"
            self.assertEqual(system.volume(sink, muted=False), system.Level(37))
            self.assertEqual(
                run.call_args_list,
                [
                    call("wpctl", "set-mute", "12", "0"),
                    call("wpctl", "get-volume", "12"),
                ],
            )

    def test_display_backlight_only(self) -> None:
        with patch.object(system, "run", return_value="display,backlight,1,2%,50") as run:
            self.assertEqual(system.brightness("intel_backlight", 0), system.Level(2, maximum=50))
            args = (
                "brightnessctl",
                "--class=backlight",
                "--device=intel_backlight",
                "--machine-readable",
            )
            self.assertEqual(run.call_args_list, [call(*args, "set", "1%"), call(*args, "info")])

    def test_wireless_hardware_switch_and_readback(self) -> None:
        props = {
            "Devices": GLib.Variant("ao", ["/device"]),
            "NetworkingEnabled": GLib.Variant("b", True),
            "WirelessEnabled": GLib.Variant("b", False),
            "WirelessHardwareEnabled": GLib.Variant("b", False),
        }
        with patch.object(system, "bus_call", return_value=GLib.Variant("(a{sv})", (props,))):
            self.assertIsNone(system.wireless())
        props["WirelessHardwareEnabled"] = GLib.Variant("b", True)
        replies = [
            GLib.Variant("()", ()),
            GLib.Variant("(a{sv})", (props,)),
            GLib.Variant("(v)", (GLib.Variant("u", 2),)),
        ]
        with patch.object(system, "bus_call", side_effect=replies) as read:
            self.assertIs(system.wireless(False), False)
            self.assertEqual(
                read.call_args_list[0].args[4].unpack(), (system.NM, "WirelessEnabled", False)
            )

    def test_bluetooth_targets_adapter_only(self) -> None:
        device = "/org/bluez/hci0"
        objects = {device: {system.ADAPTER: {"Powered": GLib.Variant("b", False)}}}
        replies = [
            GLib.Variant("(a{oa{sa{sv}}})", (objects,)),
            GLib.Variant("()", ()),
            GLib.Variant("(v)", (GLib.Variant("b", True),)),
        ]
        with patch.object(system, "bus_call", side_effect=replies) as read:
            self.assertIs(system.bluetooth(True), True)
            self.assertEqual(read.call_args_list[1].kwargs, {"timeout_ms": 5000})
            args = read.call_args_list[1].args
            self.assertEqual(args[:4], (system.BLUEZ, device, system.PROPERTIES, "Set"))
            self.assertEqual(args[4].unpack(), (system.ADAPTER, "Powered", True))

    def test_mobile_requires_a_modem_and_uses_wwan(self) -> None:
        props = {
            "Devices": GLib.Variant("ao", ["/device"]),
            "NetworkingEnabled": GLib.Variant("b", True),
            "WwanEnabled": GLib.Variant("b", True),
            "WwanHardwareEnabled": GLib.Variant("b", True),
        }
        response = GLib.Variant("(a{sv})", (props,))
        wifi = GLib.Variant("(v)", (GLib.Variant("u", 2),))
        modem = GLib.Variant("(v)", (GLib.Variant("u", 8),))
        with patch.object(
            system, "bus_call", side_effect=[response, wifi, GLib.Variant("()", ()), response, modem]
        ) as read:
            self.assertIsNone(system.mobile())
            self.assertTrue(system.mobile(True))
            self.assertEqual(read.call_args_list[2].args[4].unpack(), (system.NM, "WwanEnabled", True))

    def test_output_switch_waits_for_wireplumber(self) -> None:
        replies = [
            "",
            "id 12, type PipeWire:Interface:Node",
            subprocess.CalledProcessError(1, "wpctl"),
            "id 19, type PipeWire:Interface:Node",
        ]
        with patch.object(system, "run", side_effect=replies) as run, patch.object(system.time, "sleep"):
            self.assertEqual(system.select_sink(Sink(19, 93, "Speakers", "")), 19)
            self.assertEqual(
                run.call_args_list,
                [call("wpctl", "set-default", "19")] + [call("wpctl", "inspect", system.SINK)] * 3,
            )

    def test_no_default_does_not_retry_passive_reads(self) -> None:
        with patch.object(system, "run", return_value="") as run:
            with self.assertRaises(ValueError):
                system.default_sink()
            run.assert_called_once_with("wpctl", "inspect", system.SINK)

    def test_unconfirmed_switch_is_an_error(self) -> None:
        with (
            patch.object(system, "run", return_value="id 12, type PipeWire:Interface:Node"),
            patch.object(system.time, "sleep") as sleep,
        ):
            with self.assertRaises(ValueError):
                system.select_sink(Sink(19, 93, "Speakers", ""))
            self.assertEqual(sleep.call_count, 5)

    def test_device_errors_do_not_expose_commands(self) -> None:
        self.assertIn("too long", error_detail(subprocess.TimeoutExpired("wpctl", 2)))
        self.assertNotIn("wpctl", error_detail(subprocess.CalledProcessError(1, "wpctl")))
        self.assertEqual(
            error_detail(subprocess.CalledProcessError(1, "wpctl", stderr="Denied\n")), "Denied"
        )
        self.assertNotIn("GDBus", error_detail(GLib.Error("GDBus.Error: denied")))

    def test_ignored_writes_do_not_pass_as_success(self) -> None:
        sink = Sink(12, 54, "Headphones", "Bluetooth")
        with patch.object(system, "run", return_value="Volume: 0.80"):
            with self.assertRaises(ValueError):
                system.volume(sink, 20)
            with self.assertRaises(ValueError):
                system.volume(sink, muted=True)
        with patch.object(system, "run", return_value="display,backlight,180,90%,200"):
            with self.assertRaises(ValueError):
                system.brightness("display", 30)
