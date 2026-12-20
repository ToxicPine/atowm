import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from atowm_common.colors import palette
from generate import generate


class Theme(unittest.TestCase):
    def test_installed_palette_and_ansi_order(self) -> None:
        with TemporaryDirectory() as temp:
            output = Path(temp) / "result"
            generate(output)
            script = (output / "share/nushell/vendor/autoload/50-atowm.nu").read_text()
            lines = (output / "share/atowm/foot.ini").read_text().splitlines()
        colors = palette()
        self.assertNotIn("@palette@", script)
        self.assertIn(json.dumps(colors, indent=4), script)
        self.assertIn(f"background={colors['background'][1:]}", lines)
        for index, name in enumerate(
            ("black", "red", "green", "yellow", "blue", "magenta", "cyan", "white")
        ):
            self.assertIn(f"regular{index}={colors[name][1:]}", lines)
            self.assertIn(f"bright{index}={colors['bright_' + name][1:]}", lines)
