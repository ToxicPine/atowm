import unittest

from atowm.keybindings import Keybindings


class TestKeybindings(unittest.TestCase):
    def test_only_active_labels(self) -> None:
        keys = Keybindings({"new": [], "home": ["Alt+F2"], "workspace1": ["Super+Shift+Y"]})
        self.assertEqual(keys.legend(), ())
        self.assertEqual(keys.last_workspace(), "Create another workspace first with Alt+F2.")
        self.assertEqual(keys.hint("sidebar", "Expand"), "Expand")
        self.assertEqual(keys.badge(1), "Shift+Y")
        self.assertEqual(keys.badge(2), "")
        self.assertEqual(Keybindings({}).last_workspace(), "Create another workspace first.")
