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
    def test_stylesheet_and_greeter_roles(self) -> None:
        for pattern, reference in (
            ("atowm/src/atowm/theme/*.css", r"@(?!(?:import|keyframes)\b)(\w+)"),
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
            ROOT / "atowm/config/sway.conf",
            ROOT / "nested/header.h",
            ROOT / "nested/frame.patch",
            ROOT / "plymouth-theme/atowm.plymouth",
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
