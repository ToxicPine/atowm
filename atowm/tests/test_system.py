import socket
import subprocess
import unittest
from unittest.mock import call, patch

from atowm.status import network, system
from atowm.status.capture import Sink
from atowm.status.device import error_detail
from atowm.ui.bindings import GLib


class SystemControls(unittest.TestCase):
    def test_partial_interface_scan_cannot_establish_offline(self) -> None:
        with (
            patch.object(network.netifaces, "gateways", return_value={}),
            patch.object(network.netifaces, "interfaces", return_value=["broken", "eth0"]),
            patch.object(
                network.netifaces,
                "ifaddresses",
                side_effect=[
                    PermissionError("Cannot read interface"),
                    {},
                    PermissionError("Cannot read interface"),
                    {socket.AF_INET: [{"addr": "192.0.2.1"}]},
                ],
            ),
        ):
            with self.assertRaisesRegex(PermissionError, "Cannot read interface"):
                network.connection()
            self.assertEqual(network.connection(), (network.Link("Ethernet"), "eth0", "192.0.2.1"))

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

    def test_shared_enumeration_is_never_used_as_write_confirmation(self) -> None:
        props = {
            "Devices": GLib.Variant("ao", ["/wifi", "/modem"]),
            "NetworkingEnabled": GLib.Variant("b", True),
            "WirelessEnabled": GLib.Variant("b", False),
            "WirelessHardwareEnabled": GLib.Variant("b", True),
            "WwanEnabled": GLib.Variant("b", False),
            "WwanHardwareEnabled": GLib.Variant("b", False),
        }
        replies = [
            GLib.Variant("(a{sv})", (props,)),
            GLib.Variant("(v)", (GLib.Variant("u", 2),)),
            GLib.Variant("(v)", (GLib.Variant("u", 8),)),
        ]
        with patch.object(
            system, "bus_call", side_effect=replies + [GLib.Variant("()", ())] + replies
        ) as read:
            inventory = system.network_devices()
            self.assertEqual(system.wireless(inventory=inventory), system.RadioState(False))
            self.assertEqual(
                system.mobile(inventory=inventory), system.RadioState(None, "Hardware blocked")
            )
            self.assertEqual(read.call_count, 3)
            system.wireless(False, inventory=inventory)
            self.assertEqual(read.call_count, 7)

    def test_wireless_hardware_switch_and_readback(self) -> None:
        props = {
            "Devices": GLib.Variant("ao", ["/device"]),
            "NetworkingEnabled": GLib.Variant("b", True),
            "WirelessEnabled": GLib.Variant("b", False),
            "WirelessHardwareEnabled": GLib.Variant("b", False),
        }

        def read_radio() -> system.RadioState | None:
            responses = [GLib.Variant("(a{sv})", (props,)), GLib.Variant("(v)", (GLib.Variant("u", 2),))]
            with patch.object(system, "bus_call", side_effect=responses):
                return system.wireless()

        self.assertEqual(read_radio(), system.RadioState(None, "Hardware blocked"))
        props["NetworkingEnabled"] = GLib.Variant("b", False)
        self.assertEqual(read_radio(), system.RadioState(None, "Networking disabled"))
        props["NetworkingEnabled"] = GLib.Variant("b", True)
        props["WirelessHardwareEnabled"] = GLib.Variant("b", True)
        replies = [
            GLib.Variant("()", ()),
            GLib.Variant("(a{sv})", (props,)),
            GLib.Variant("(v)", (GLib.Variant("u", 2),)),
        ]
        with patch.object(system, "bus_call", side_effect=replies) as read:
            self.assertEqual(system.wireless(False), system.RadioState(False))
            self.assertEqual(
                read.call_args_list[0].args[4].unpack(), (system.NM, "WirelessEnabled", False)
            )

    def test_wifi_uses_active_access_point_even_without_default_route(self) -> None:
        props = {
            "Devices": GLib.Variant("ao", ["/wifi0", "/wifi1"]),
            "NetworkingEnabled": GLib.Variant("b", True),
            "WirelessEnabled": GLib.Variant("b", True),
            "WirelessHardwareEnabled": GLib.Variant("b", True),
        }
        state = GLib.Variant("(a{sv})", (props,))
        wifi = GLib.Variant("(v)", (GLib.Variant("u", 2),))
        offline = GLib.Variant("(v)", (GLib.Variant("u", 30),))
        authenticating = GLib.Variant("(v)", (GLib.Variant("u", 60),))
        activated = GLib.Variant("(v)", (GLib.Variant("u", 100),))
        active = GLib.Variant("(v)", (GLib.Variant("o", "/ap"),))
        ap = GLib.Variant("(a{sv})", ({"Ssid": GLib.Variant("ay", list("Café".encode()))},))
        with (
            patch.object(system, "bus_call", side_effect=[state, wifi, wifi] * 3),
            patch.object(
                network,
                "read",
                side_effect=[
                    offline,
                    activated,
                    active,
                    ap,
                    authenticating,
                    offline,
                    GLib.Error("AP gone"),
                ],
            ) as read,
        ):
            self.assertEqual(system.wireless(), system.RadioState(True, "Café"))
            self.assertEqual(read.call_args_list[1].args[1], "/wifi1")
            self.assertEqual(system.wireless(), system.RadioState(True, "Not connected"))
            self.assertEqual(system.wireless(), system.RadioState(True, "Connection unknown"))

    def test_hidden_network_keeps_top_bar_label(self) -> None:
        activated = GLib.Variant("(v)", (GLib.Variant("u", 100),))
        active = GLib.Variant("(v)", (GLib.Variant("o", "/ap"),))
        hidden = GLib.Variant("(a{sv})", ({"Ssid": GLib.Variant("ay", [])},))
        with patch.object(network, "read", side_effect=[activated, active, hidden, active, hidden]):
            self.assertEqual(network.wifi_detail(["/wifi0"]), "Connected")
            self.assertEqual(network.active_wifi("/wifi0"), network.Link("Wi-Fi"))

    def test_bluetooth_shows_only_connections_on_the_controlled_adapter(self) -> None:
        adapter = "/org/bluez/hci0"

        def device(
            alias: str, connected: bool, path: str = adapter
        ) -> dict[str, dict[str, GLib.Variant]]:
            return {
                "org.bluez.Device1": {
                    "Adapter": GLib.Variant("o", path),
                    "Alias": GLib.Variant("s", alias),
                    "Connected": GLib.Variant("b", connected),
                }
            }

        objects = {
            adapter: {system.ADAPTER: {"Powered": GLib.Variant("b", True)}},
            "/keyboard": device("Keyboard", False),
            "/other": device("Other", True, "/org/bluez/hci1"),
        }
        with patch.object(system, "bus_call") as read:
            read.return_value = GLib.Variant("(a{oa{sa{sv}}})", (objects,))
            self.assertEqual(system.bluetooth(), system.RadioState(True))
            objects["/audio"] = device("AA-BB-CC-DD-EE-FF", True)
            objects["/audio"]["org.bluez.Device1"]["Address"] = GLib.Variant("s", "AA:BB:CC:DD:EE:FF")
            read.return_value = GLib.Variant("(a{oa{sa{sv}}})", (objects,))
            self.assertEqual(system.bluetooth(), system.RadioState(True, "1 device"))
            objects["/audio"] = device("Headphones", True)
            read.return_value = GLib.Variant("(a{oa{sa{sv}}})", (objects,))
            self.assertEqual(system.bluetooth(), system.RadioState(True, "Headphones"))
            objects["/keyboard"] = device("Keyboard", True)
            read.return_value = GLib.Variant("(a{oa{sa{sv}}})", (objects,))
            self.assertEqual(system.bluetooth(), system.RadioState(True, "2 devices"))
            objects[adapter][system.ADAPTER]["Powered"] = GLib.Variant("b", False)
            read.return_value = GLib.Variant("(a{oa{sa{sv}}})", (objects,))
            self.assertEqual(system.bluetooth(), system.RadioState(False))

    def test_mobile_details_require_a_connected_modem(self) -> None:
        modem = {"State": GLib.Variant("i", 8), "AccessTechnologies": GLib.Variant("u", 1 << 15)}
        carrier = {"OperatorName": GLib.Variant("s", "Vodafone")}
        objects = {"/modem": {network.MM + ".Modem": modem, network.MM + ".Modem.Modem3gpp": carrier}}
        with patch.object(network, "read") as read:
            read.return_value = GLib.Variant("(a{oa{sa{sv}}})", (objects,))
            self.assertEqual(network.mobile_detail(), "Not connected")
            modem["State"] = GLib.Variant("i", 11)
            read.return_value = GLib.Variant("(a{oa{sa{sv}}})", (objects,))
            self.assertEqual(network.mobile_detail(), "Vodafone · 5G")
            carrier.clear()
            read.return_value = GLib.Variant("(a{oa{sa{sv}}})", (objects,))
            self.assertEqual(network.mobile_detail(), "5G")

    def test_bluetooth_targets_adapter_only(self) -> None:
        device = "/org/bluez/hci0"
        objects = {device: {system.ADAPTER: {"Powered": GLib.Variant("b", False)}}}
        replies = [
            GLib.Variant("(a{oa{sa{sv}}})", (objects,)),
            GLib.Variant("()", ()),
            GLib.Variant("(v)", (GLib.Variant("b", True),)),
        ]
        with patch.object(system, "bus_call", side_effect=replies) as read:
            self.assertEqual(system.bluetooth(True), system.RadioState(True))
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
        with (
            patch.object(
                system, "bus_call", side_effect=[response, wifi, GLib.Variant("()", ()), response, modem]
            ) as read,
            patch.object(network, "read", side_effect=GLib.Error("No modem information")),
        ):
            self.assertIsNone(system.mobile())
            self.assertEqual(system.mobile(True), system.RadioState(True, "Connection unknown"))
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
