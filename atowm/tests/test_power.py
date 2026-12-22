import unittest
from unittest.mock import patch

from atowm.status import power
from atowm.ui.bindings import GLib


class PowerProfiles(unittest.TestCase):
    def test_power_modes_follow_the_daemon_and_confirm_writes(self) -> None:
        modes = ("power-saver", "balanced", "vendor-quiet")
        props = {
            "ActiveProfile": GLib.Variant("s", "vendor-quiet"),
            "Profiles": GLib.Variant(
                "aa{sv}", [{"Profile": GLib.Variant("s", m)} for m in (*modes, "balanced")]
            ),
        }
        reply = GLib.Variant("(a{sv})", (props,))
        with patch.object(power, "call", side_effect=[GLib.Variant("()", ()), reply]) as bus:
            self.assertEqual(power.profiles("vendor-quiet"), power.Profiles("vendor-quiet", modes))
            write, read = bus.call_args_list
            self.assertEqual(write.args[3], "Set")
            self.assertEqual(write.args[4].unpack(), (power.SERVICE, "ActiveProfile", "vendor-quiet"))
            self.assertEqual(read.args[3], "GetAll")
        with patch.object(power, "call", side_effect=[GLib.Variant("()", ()), reply]):
            with self.assertRaisesRegex(ValueError, "did not confirm"):
                power.profiles("balanced")
        with patch.object(
            power, "call", side_effect=[GLib.Variant("()", ()), GLib.Error(), reply]
        ) as bus:
            self.assertEqual(power.profiles("vendor-quiet").active, "vendor-quiet")
            self.assertEqual([c.args[3] for c in bus.call_args_list], ["Set", "GetAll", "GetAll"])
        props["ActiveProfile"] = GLib.Variant("s", "missing")
        with patch.object(power, "call", return_value=GLib.Variant("(a{sv})", (props,))):
            with self.assertRaisesRegex(ValueError, "No available power mode"):
                power.profiles()
