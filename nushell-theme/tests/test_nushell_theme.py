import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from atowm_common.colors import palette
from nushell_theme import generate


class NushellTheme(unittest.TestCase):
    def test_installed_palette(self) -> None:
        with TemporaryDirectory() as temp:
            output = Path(temp) / "result"
            generate(output)
            script = (output / "share/nushell/vendor/autoload/50-atowm.nu").read_text()
        colors = palette()
        self.assertNotIn("@palette@", script)
        self.assertIn(json.dumps(colors, indent=4), script)
