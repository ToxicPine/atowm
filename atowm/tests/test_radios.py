import socket
import unittest
from unittest.mock import patch

from atowm.status import network, radios
from atowm.ui.bindings import GLib


class Radios(unittest.TestCase):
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
            radios, "bus_call", side_effect=replies + [GLib.Variant("()", ())] + replies
        ) as read:
            inventory = radios.network_devices()
            self.assertEqual(radios.wireless(inventory=inventory), radios.RadioState(False))
            self.assertEqual(
                radios.mobile(inventory=inventory), radios.RadioState(None, "Hardware blocked")
            )
            self.assertEqual(read.call_count, 3)
            radios.wireless(False, inventory=inventory)
            self.assertEqual(read.call_count, 7)

    def test_wireless_hardware_switch_and_readback(self) -> None:
        props = {
            "Devices": GLib.Variant("ao", ["/device"]),
            "NetworkingEnabled": GLib.Variant("b", True),
            "WirelessEnabled": GLib.Variant("b", False),
            "WirelessHardwareEnabled": GLib.Variant("b", False),
        }

        def read_radio() -> radios.RadioState | None:
            responses = [GLib.Variant("(a{sv})", (props,)), GLib.Variant("(v)", (GLib.Variant("u", 2),))]
            with patch.object(radios, "bus_call", side_effect=responses):
                return radios.wireless()

        self.assertEqual(read_radio(), radios.RadioState(None, "Hardware blocked"))
        props["NetworkingEnabled"] = GLib.Variant("b", False)
        self.assertEqual(read_radio(), radios.RadioState(None, "Networking disabled"))
        props["NetworkingEnabled"] = GLib.Variant("b", True)
        props["WirelessHardwareEnabled"] = GLib.Variant("b", True)
        replies = [
            GLib.Variant("()", ()),
            GLib.Variant("(a{sv})", (props,)),
            GLib.Variant("(v)", (GLib.Variant("u", 2),)),
        ]
        with patch.object(radios, "bus_call", side_effect=replies) as read:
            self.assertEqual(radios.wireless(False), radios.RadioState(False))
            self.assertEqual(
                read.call_args_list[0].args[4].unpack(), (radios.NM, "WirelessEnabled", False)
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
            patch.object(radios, "bus_call", side_effect=[state, wifi, wifi] * 3),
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
            self.assertEqual(radios.wireless(), radios.RadioState(True, "Café"))
            self.assertEqual(read.call_args_list[1].args[1], "/wifi1")
            self.assertEqual(radios.wireless(), radios.RadioState(True, "Not connected"))
            self.assertEqual(radios.wireless(), radios.RadioState(True, "Connection unknown"))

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
            adapter: {radios.ADAPTER: {"Powered": GLib.Variant("b", True)}},
            "/keyboard": device("Keyboard", False),
            "/other": device("Other", True, "/org/bluez/hci1"),
        }
        with patch.object(radios, "bus_call") as read:
            read.return_value = GLib.Variant("(a{oa{sa{sv}}})", (objects,))
            self.assertEqual(radios.bluetooth(), radios.RadioState(True))
            objects["/audio"] = device("AA-BB-CC-DD-EE-FF", True)
            objects["/audio"]["org.bluez.Device1"]["Address"] = GLib.Variant("s", "AA:BB:CC:DD:EE:FF")
            read.return_value = GLib.Variant("(a{oa{sa{sv}}})", (objects,))
            self.assertEqual(radios.bluetooth(), radios.RadioState(True, "1 device"))
            objects["/audio"] = device("Headphones", True)
            read.return_value = GLib.Variant("(a{oa{sa{sv}}})", (objects,))
            self.assertEqual(radios.bluetooth(), radios.RadioState(True, "Headphones"))
            objects["/keyboard"] = device("Keyboard", True)
            read.return_value = GLib.Variant("(a{oa{sa{sv}}})", (objects,))
            self.assertEqual(radios.bluetooth(), radios.RadioState(True, "2 devices"))
            objects[adapter][radios.ADAPTER]["Powered"] = GLib.Variant("b", False)
            read.return_value = GLib.Variant("(a{oa{sa{sv}}})", (objects,))
            self.assertEqual(radios.bluetooth(), radios.RadioState(False))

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
        objects = {device: {radios.ADAPTER: {"Powered": GLib.Variant("b", False)}}}
        replies = [
            GLib.Variant("(a{oa{sa{sv}}})", (objects,)),
            GLib.Variant("()", ()),
            GLib.Variant("(v)", (GLib.Variant("b", True),)),
        ]
        with patch.object(radios, "bus_call", side_effect=replies) as read:
            self.assertEqual(radios.bluetooth(True), radios.RadioState(True))
            self.assertEqual(read.call_args_list[1].kwargs, {"timeout_ms": 5000})
            args = read.call_args_list[1].args
            self.assertEqual(args[:4], (radios.BLUEZ, device, radios.PROPERTIES, "Set"))
            self.assertEqual(args[4].unpack(), (radios.ADAPTER, "Powered", True))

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
                radios, "bus_call", side_effect=[response, wifi, GLib.Variant("()", ()), response, modem]
            ) as read,
            patch.object(network, "read", side_effect=GLib.Error("No modem information")),
        ):
            self.assertIsNone(radios.mobile())
            self.assertEqual(radios.mobile(True), radios.RadioState(True, "Connection unknown"))
            self.assertEqual(read.call_args_list[2].args[4].unpack(), (radios.NM, "WwanEnabled", True))
