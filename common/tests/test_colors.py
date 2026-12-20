import unittest
from unittest.mock import patch

from atowm_common import colors
from atowm_common.colors import HUES, accent, oklch, palette, ui_colors


class SharedPalette(unittest.TestCase):
    def test_desktop_and_terminal_share_one_palette(self) -> None:
        colors._load.cache_clear()
        with patch.object(colors, "_build", wraps=colors._build) as build:
            terminal = palette()
            terminal.clear()
            self.assertIn("focus", ui_colors())
            self.assertIn("cyan", palette())
            self.assertEqual(build.call_count, 0 if colors.PALETTE_PATH.is_file() else 1)

    @staticmethod
    def luminance(color: str) -> float:
        def linear(byte: int) -> float:
            c = byte / 255
            return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

        red, green, blue = map(linear, bytes.fromhex(color[1:]))
        return 0.2126 * red + 0.7152 * green + 0.0722 * blue

    def test_contrast_after_srgb_conversion(self) -> None:
        colors = palette()
        light = {key: self.luminance(color) + 0.05 for key, color in colors.items()}
        for name in (*HUES, "white"):
            self.assertGreaterEqual(light[name] / light["background"], 7, name)
            self.assertGreater(light[f"bright_{name}"], light[name], name)
        self.assertGreaterEqual(light["bright_black"] / light["background"], 4.5)
        self.assertGreaterEqual(light["separator"] / light["background"], 3)
        self.assertGreaterEqual(light["bright_white"] / light["selection"], 7)

    def test_neutral_endpoints(self) -> None:
        self.assertEqual(oklch(0, 0, 0), "#000000")
        self.assertEqual(oklch(1, 0, 0), "#ffffff")

    def test_desktop_contrast_and_frame_hierarchy(self) -> None:
        light = {key: self.luminance(color) + 0.05 for key, color in ui_colors().items()}
        for surface in ("panel", "selection", "primaryLight", "barTop"):
            self.assertGreaterEqual(light["text"] / light[surface], 4.5, surface)
        for lower, upper in (
            ("divider", "desktopEdge"),
            ("desktopEdge", "activeFrame"),
            ("idleFrame", "inactiveFrame"),
            ("inactiveFrame", "activeFrame"),
        ):
            self.assertLess(light[lower], light[upper])


class MonitorAccents(unittest.TestCase):
    def test_gamut_and_separation(self) -> None:
        self.assertEqual(accent(0), "#91dad9")
        for index in range(16):
            self.assertRegex(accent(index), "^#[0-9a-f]{6}$")
        colors = [bytes.fromhex(accent(index)[1:]) for index in range(4)]
        for i, color in enumerate(colors):
            for other in colors[:i]:
                self.assertGreater(max(abs(a - b) for a, b in zip(color, other)), 40)
