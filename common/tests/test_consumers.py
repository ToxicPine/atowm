"""Catch stale role names without launching a Linux session."""

import json
import re
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from atowm_common.colors import ui_colors

ROOT = Path(__file__).resolve().parents[2]


class Consumers(unittest.TestCase):
    def test_ui_color_references(self) -> None:
        for pattern, reference in (
            ("viewer/src/atowm_viewer/*.css", r"@([a-zA-Z_]\w*)"),
            ("common/src/atowm_common/*.css", r"@([a-zA-Z_]\w*)"),
            ("greeter/ui/*.qml", r"Theme\.colors\.(\w+)"),
        ):
            paths = list(ROOT.glob(pattern))
            self.assertTrue(paths, pattern)
            for path in paths:
                with self.subTest(path=path.name):
                    source = path.read_text()
                    self.assertEqual(set(re.findall(reference, source)) - ui_colors().keys(), set())
                    self.assertNotRegex(source, r"#[0-9a-fA-F]{6}\b")

    def test_native_templates_render(self) -> None:
        templates = [
            ROOT / "gtk4-theme/gtk4.css",
            ROOT / "plymouth-theme/atowm.plymouth",
            *ROOT.glob("atowm/themes/prophecy/art/*.svg"),
            *ROOT.glob("nested/packaging/atowm-nested.svg"),
            *ROOT.glob("plymouth-theme/*.svg"),
            *ROOT.glob("art/*.svg"),
            *ROOT.glob("greeter/ui/icons/*.svg"),
        ]
        with TemporaryDirectory() as temp:
            palette = Path(temp) / "palette.json"
            palette.write_text(json.dumps({"ui": dict(ui_colors())}))
            subprocess.run(
                [sys.executable, "-I", ROOT / "common/render.py", palette],
                input="\n".join(path.read_text() for path in templates),
                text=True,
                stdout=subprocess.DEVNULL,
                check=True,
            )
