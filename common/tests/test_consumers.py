"""Catch stale role names without launching a Linux session."""

import ast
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
        stylesheet = (ROOT / "atowm/src/atowm/theme/style.css").read_text()
        aliases = set(re.findall(r"@define-color (\w+) @\w+;", stylesheet))
        for pattern, reference in (
            ("atowm/src/atowm/theme/*.css", r"@(?!(?:import|keyframes|define-color)\b)([a-zA-Z_]\w*)"),
            ("atowm/src/atowm/**/*.py", r"""(?:\brgb\(["']|COLORS\[["']|@define-color \w+ @)(\w+)"""),
            ("greeter/ui/*.qml", r"Theme\.colors\.(\w+)"),
        ):
            paths = list(ROOT.glob(pattern))
            self.assertTrue(paths, pattern)
            for path in paths:
                with self.subTest(path=path.name):
                    source = path.read_text()
                    roles = set(ui_colors())
                    if path.suffix == ".css":
                        roles.update(aliases)
                    self.assertEqual(set(re.findall(reference, source)) - roles, set())
                    self.assertNotRegex(source, r"#[0-9a-fA-F]{6}\b")

    def test_paint_color_references(self) -> None:
        # Cairo primitives accept role names as well as patterns. Include
        # gradient stops and conditionals that a direct rgb() scan would miss.
        primitives = {"bevel", "fill", "line", "plate", "ramp", "rgb"}
        roles = ui_colors()
        for path in (ROOT / "atowm/src/atowm").rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
                    continue
                if node.func.id in primitives:
                    for part in ast.walk(node):
                        if isinstance(part, ast.Constant) and isinstance(part.value, str):
                            self.assertIn(part.value, roles, f"{path.name}:{part.lineno}")

    def test_native_templates_render(self) -> None:
        templates = [
            ROOT / "atowm/config/sway.conf",
            ROOT / "nested/header.h",
            ROOT / "nested/frame.patch",
            ROOT / "gtk4-theme/gtk4.css",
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
