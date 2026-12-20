import unittest
from unittest.mock import call, patch

from atowm.status import system
from atowm.ui.bindings import GLib


class SystemControls(unittest.TestCase):
    def test_volume_and_mute_are_independent(self) -> None:
        with patch.object(system, "run", return_value="Volume: 0.37 [MUTED]") as run:
            self.assertEqual(system.volume(37), system.Level(37, True))
            self.assertEqual(
                run.call_args_list,
                [
                    call("wpctl", "set-volume", system.SINK, "37%"),
                    call("wpctl", "get-volume", system.SINK),
                ],
            )
            run.reset_mock()
            run.return_value = "Volume: 0.37"
            self.assertEqual(system.volume(muted=False), system.Level(37))
            self.assertEqual(
                run.call_args_list,
                [
                    call("wpctl", "set-mute", system.SINK, "0"),
                    call("wpctl", "get-volume", system.SINK),
                ],
            )

    def test_display_backlight_only(self) -> None:
        with patch.object(system, "run", return_value="display,backlight,1,2%,50") as run:
            self.assertEqual(system.brightness(0), system.Level(2))
            args = ("brightnessctl", "--class=backlight", "--machine-readable")
            self.assertEqual(run.call_args_list, [call(*args, "set", "1%"), call(*args, "info")])

    def test_wireless_hardware_switch_and_readback(self) -> None:
        props = {
            "RadioFlags": GLib.Variant("u", 1),
            "NetworkingEnabled": GLib.Variant("b", True),
            "WirelessEnabled": GLib.Variant("b", False),
            "WirelessHardwareEnabled": GLib.Variant("b", False),
        }
        with patch.object(system, "bus_call", return_value=GLib.Variant("(a{sv})", (props,))):
            self.assertIsNone(system.wireless())
        props["WirelessHardwareEnabled"] = GLib.Variant("b", True)
        with patch.object(system, "bus_call", return_value=GLib.Variant("(a{sv})", (props,))) as read:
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
            args = read.call_args_list[1].args
            self.assertEqual(args[:4], (system.BLUEZ, device, system.PROPERTIES, "Set"))
            self.assertEqual(args[4].unpack(), (system.ADAPTER, "Powered", True))
