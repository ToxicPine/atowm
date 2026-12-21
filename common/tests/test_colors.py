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

    def test_tone_order_survives_gamut_mapping(self) -> None:
        for name, scale in colors._scales().items():
            light = [self.luminance(scale[tone]) for tone in colors.TONES]
            self.assertTrue(all(a < b for a, b in zip(light, light[1:])), name)

    def test_semantic_hierarchy(self) -> None:
        ui = ui_colors()
        for roles in (
            ("steelDeep", "steelShade", "steel", "steelLight", "steelEdge", "iconMuted"),
            ("iconMuted", "steelSecondary", "steelText"),
            ("textSecondary", "steelText", "reflection"),
            ("textHint", "glassText", "glassHighlight"),
            ("enamelDeep", "enamelShade", "enamel", "enamelRaised", "enamelEdge", "enamelLight"),
            (
                "glassDeep",
                "glass",
                "glassRaised",
                "glassEdge",
                "glassLight",
                "glassText",
                "glassHighlight",
            ),
            ("canvasInset", "canvas", "canvasRaised", "canvasHigh"),
            ("surfaceInset", "surface", "surfaceRaised", "surfaceHigh", "surfaceTinted"),
            ("surface", "surfaceHover", "surfacePressed", "selection"),
            (
                "divider",
                "borderSubtle",
                "border",
                "borderStrong",
                "borderActive",
                "borderEmphasis",
                "borderHover",
            ),
            ("textSubtle", "textMuted", "textSecondary", "text", "textStrong"),
        ):
            for lower, upper in zip(roles, roles[1:]):
                self.assertLess(self.luminance(ui[lower]), self.luminance(ui[upper]), (lower, upper))

    def test_ui_contrast(self) -> None:
        light = {key: self.luminance(color) + 0.05 for key, color in ui_colors().items()}
        for background, foregrounds in (
            ("steelLight", ("textSecondary", "steelSecondary", "steelText", "glassHighlight")),
            ("steelLight", ("focus", "info", "success", "warning", "danger")),
            ("surfaceInset", ("textHint", "glassText")),
            ("enamelRaised", ("text", "glassText", "warning")),
            ("enamelShade", ("textMuted", "text", "danger")),
            ("glass", ("glassText", "glassHighlight", "accentHighlight", "warning", "success", "danger")),
            ("glassDeep", ("glassText", "glassHighlight", "glassLight")),
            ("glassRaised", ("glassText", "glassHighlight", "accentHighlight", "info", "warning", "success")),
            ("surface", ("text", "textSubtle", "textMuted")),
            ("surfaceHover", ("textSubtle", "textMuted")),
            ("surfaceTinted", ("textStrong", "textSecondary", "textMuted")),
            (
                "selection",
                ("textOnFill", "textOnFillMuted", "textMuted", "info", "success", "warning", "danger"),
            ),
            ("primaryStrong", ("text", "warning", "accentHighlight", "reflection")),
            ("primaryBright", ("text", "textOnFill", "reflection")),
            ("canvasHigh", ("text", "textSecondary", "info", "warning", "danger")),
        ):
            for foreground in foregrounds:
                self.assertGreaterEqual(
                    light[foreground] / light[background], 4.5, (foreground, background)
                )
        for role in ("iconMuted", "signalInfo", "signalSuccess", "signalWarning", "signalDanger"):
            self.assertGreaterEqual(light[role] / light["canvasHigh"], 3, role)
            self.assertGreaterEqual(light[role] / light["steelLight"], 3, role)
        for background in ("surfaceInset", "selection", "primaryBright", "glass", "glassRaised"):
            self.assertGreaterEqual(light["focus"] / light[background], 3, background)
        self.assertGreaterEqual(light["glassLight"] / light["glass"], 3)

    def test_terminal_uses_shared_roles(self) -> None:
        terminal, ui = palette(), ui_colors()
        self.assertEqual(terminal["background"], ui["surfaceInset"])
        self.assertEqual(terminal["selection"], ui["selection"])
        self.assertEqual(terminal["separator"], ui["borderEmphasis"])
        self.assertEqual(terminal["bright_white"], ui["textStrong"])


class MonitorAccents(unittest.TestCase):
    def test_gamut_and_separation(self) -> None:
        self.assertEqual(accent(0), "#91dad9")
        for index in range(16):
            self.assertRegex(accent(index), "^#[0-9a-f]{6}$")
        colors = [bytes.fromhex(accent(index)[1:]) for index in range(4)]
        for i, color in enumerate(colors):
            for other in colors[:i]:
                self.assertGreater(max(abs(a - b) for a, b in zip(color, other)), 40)
