import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from atowm_common.colors import palette
from kitty_theme import generate


class KittyTheme(unittest.TestCase):
    def test_installed_palette_and_ansi_order(self) -> None:
        with TemporaryDirectory() as temp:
            output = Path(temp) / "result"
            generate(output)
            lines = (output / "share/atowm/kitty.conf").read_text().splitlines()
        colors = palette()
        self.assertIn(f"background {colors['background']}", lines)
        for index, name in enumerate(
            ("black", "red", "green", "yellow", "blue", "magenta", "cyan", "white")
        ):
            self.assertIn(f"color{index} {colors[name]}", lines)
            self.assertIn(f"color{index + 8} {colors['bright_' + name]}", lines)
