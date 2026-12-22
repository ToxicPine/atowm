import unittest
from unittest.mock import patch

from atowm.session import sway
from atowm.status.keyboard import Layouts


class KeyboardLayouts(unittest.TestCase):
    def test_group_indices_survive_variants_unknown_names_and_mixed_selection(self) -> None:
        names = ["English (US)", "English (Dvorak)", None, "German"]
        board = {"type": "keyboard", "xkb_layout_names": names, "xkb_active_layout_index": 0}
        fixed = {"type": "keyboard", "xkb_layout_names": ["English (US)"]}
        with patch.object(
            sway, "query", return_value=[fixed, board, dict(board, xkb_active_layout_index=3)]
        ):
            self.assertEqual(
                Layouts.read(),
                Layouts(
                    ("English (US)", "English (Dvorak)", "Layout 3", "German"),
                    ("1", "2", "3", "DE"),
                    None,
                ),
            )

    def test_incompatible_keyboard_indices_cannot_be_switched_together(self) -> None:
        names = ["German", "French"]
        board = {"type": "keyboard", "xkb_layout_names": names, "xkb_active_layout_index": 0}
        with patch.object(
            sway, "query", return_value=[board, dict(board, xkb_layout_names=names[::-1])]
        ):
            with self.assertRaisesRegex(ValueError, "different layout lists"):
                Layouts.read()
