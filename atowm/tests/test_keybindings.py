import unittest

from atowm.keybindings import DEFAULTS, Keybindings


class TestKeybindings(unittest.TestCase):
    def test_packaged_defaults(self) -> None:
        self.assertEqual(DEFAULTS.first("launcher"), "Super+D")
        self.assertEqual(DEFAULTS.first("terminal"), "Super+Enter")
        self.assertEqual(DEFAULTS.first("guideHold"), "Super")
        self.assertEqual(DEFAULTS.badge(7), "7")
        self.assertEqual(DEFAULTS.labels["previousTab"], ["Super+Left", "Super+["])
        self.assertEqual(len(DEFAULTS.legend()), 4)

    def test_only_active_labels(self) -> None:
        keys = Keybindings({"new": [], "home": ["Alt+F2"], "workspace1": ["Super+Shift+Y"]})
        self.assertEqual(keys.legend(), ())
        self.assertEqual(keys.last_workspace(), "Create another workspace first with Alt+F2.")
        self.assertEqual(keys.hint("sidebar", "Expand"), "Expand")
        self.assertEqual(keys.badge(1), "Shift+Y")
        self.assertEqual(keys.badge(2), "")
        self.assertEqual(Keybindings({}).last_workspace(), "Create another workspace first.")

    def test_primary_hint_and_full_reference(self) -> None:
        keys = Keybindings({"launcher": ["Alt+F2", "Super+Y"], "history": []})
        self.assertEqual(keys.legend(), (("Alt+F2", "Apps"),))
        self.assertEqual(
            keys.rows(("launcher", "Apps"), ("history", "History")), (("Alt+F2 or Super+Y", "Apps"),)
        )
