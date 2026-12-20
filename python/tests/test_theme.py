import unittest

from atowm.theme.accents import accent, oklch
from atowm.theme.palette import HUES, foot_config, palette


class TerminalPalette(unittest.TestCase):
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

    def test_ansi_order_and_gamut(self) -> None:
        self.assertEqual(oklch(0, 0, 0), "#000000")
        self.assertEqual(oklch(1, 0, 0), "#ffffff")
        self.assertEqual(accent(0), "#91dad9")
        colors = palette()
        lines = foot_config(colors).splitlines()
        for index, name in enumerate(
            ("black", "red", "green", "yellow", "blue", "magenta", "cyan", "white")
        ):
            self.assertIn(f"regular{index}={colors[name][1:]}", lines)
            self.assertIn(f"bright{index}={colors['bright_' + name][1:]}", lines)


class MonitorAccents(unittest.TestCase):
    def test_gamut_and_separation(self) -> None:
        for index in range(360):
            self.assertRegex(accent(index), "^#[0-9a-f]{6}$")
        colors = [bytes.fromhex(accent(index)[1:]) for index in range(4)]
        for i, color in enumerate(colors):
            for other in colors[:i]:
                self.assertGreater(max(abs(a - b) for a, b in zip(color, other)), 40)
