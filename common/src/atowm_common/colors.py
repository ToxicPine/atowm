"""Shared tonal scales, UI roles and ANSI slots for the atowm themes."""

from __future__ import annotations

import json
from collections.abc import Mapping
from functools import cache
from math import cos, radians, sin
from pathlib import Path
from types import MappingProxyType


def _linear_rgb(lightness: float, a: float, b: float) -> tuple[float, float, float]:
    l_ = (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m = (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s = (lightness - 0.0894841775 * a - 1.2914855480 * b) ** 3
    return (
        4.0767416621 * l_ - 3.3077115913 * m + 0.2309699292 * s,
        -1.2684380046 * l_ + 2.6097574011 * m - 0.3413193965 * s,
        -0.0041960863 * l_ - 0.7034186147 * m + 1.7076147010 * s,
    )


def _srgb(channel: float) -> int:
    encoded = 12.92 * channel if channel <= 0.0031308 else 1.055 * channel ** (1 / 2.4) - 0.055
    return round(encoded * 255)


@cache
def oklch(lightness: float, chroma: float, hue: float) -> str:
    """Map into sRGB by reducing chroma, preserving lightness and hue."""
    angle = radians(hue)
    x, y = cos(angle), sin(angle)
    rgb = _linear_rgb(lightness, chroma * x, chroma * y)
    if min(rgb) < 0 or max(rgb) > 1:
        low, high = 0.0, chroma
        for _ in range(16):
            mid = (low + high) / 2
            sample = _linear_rgb(lightness, mid * x, mid * y)
            if min(sample) >= 0 and max(sample) <= 1:
                low = mid
            else:
                high = mid
        rgb = _linear_rgb(lightness, low * x, low * y)
    return "#" + "".join(f"{_srgb(c):02x}" for c in rgb)


# OKLCH lightness percentages. Use finer steps for dark layers and near-white text.
TONES = (0, *range(12, 30, 2), *range(32, 89, 4), *range(90, 101, 2))
HUES = {"red": 16, "green": 155, "yellow": 77, "blue": 248, "magenta": 339, "cyan": 195}
ANSI = ("black", *HUES, "white")
PALETTE_PATH = Path(__file__).with_name("palette.json")


@cache
def accent(index: int) -> str:
    # Output identities are open-ended. Start at cyan and rotate by the golden angle.
    return oklch(0.84, 0.072, HUES["cyan"] - 137.508 * index)


def _scale(hue: float, chroma: float, *, shadows: float = 0.35, lights: float = 0.69) -> dict[int, str]:
    """Taper saturation towards black and white before gamut mapping."""

    def swatch(lightness: float) -> str:
        c = min(chroma, shadows * lightness, lights * (1 - lightness))
        return oklch(lightness, c, hue)

    return {tone: swatch(tone / 100) for tone in TONES}


def _scales() -> dict[str, dict[int, str]]:
    # Every family has the same steps, regardless of where it is used.
    return {
        "steel": _scale(275, 0.012, lights=0.10),
        "oxide": _scale(10, 0.112, shadows=0.24),
        "glacier": _scale(208, 0.068, shadows=0.15, lights=0.55),
        "graphite": _scale(325, 0.02, shadows=0.06),
        "wine": _scale(355, 0.08, shadows=0.18),
        "rose": _scale(8, 0.12, shadows=0.26, lights=0.26),
        "pearl": _scale(15, 0.03, shadows=0.10, lights=0.50),
        "ice": _scale(200, 0.095, shadows=0.16, lights=1.2),
        "amber": _scale(65, 0.12),
        **{name: _scale(hue, 0.15) for name, hue in HUES.items()},
    }


# Material names describe the finish, independent of the source color family.
# The same roles feed CSS, vector drawing and native frame templates.
MATERIALS = {
    "steel": (
        "steel",
        {"Deep": 22, "Shade": 28, "": 36, "Light": 40, "Edge": 48, "Secondary": 84, "Text": 96},
    ),
    "enamel": ("oxide", {"Deep": 20, "Shade": 26, "": 32, "Raised": 40, "Edge": 52, "Light": 60}),
    "glass": (
        "glacier",
        {"Deep": 26, "": 40, "Raised": 44, "Edge": 56, "Light": 72, "Text": 88, "Highlight": 98},
    ),
}


def _ui(scales: dict[str, dict[int, str]]) -> dict[str, str]:
    """Assign reusable roles. Widgets own their gradients, opacity and state transitions."""
    neutral, surface, tint = scales["graphite"], scales["wine"], scales["rose"]
    ink, primary, accent = scales["pearl"], scales["red"], scales["ice"]
    materials = {
        name + variant: scales[family][tone]
        for name, (family, variants) in MATERIALS.items()
        for variant, tone in variants.items()
    }
    return {
        **materials,
        # Layers, ordered from recessed to elevated within each surface family.
        "canvasInset": neutral[18],
        "canvas": neutral[20],
        "canvasRaised": neutral[22],
        "canvasHigh": neutral[24],
        "surfaceInset": surface[16],
        "surface": surface[18],
        "surfaceRaised": surface[20],
        "surfaceHigh": surface[24],
        "surfaceTinted": tint[28],
        "surfaceHover": tint[28],
        "surfacePressed": tint[36],
        "selection": primary[40],
        "selectionMuted": tint[32],
        # The on-fill pair is warm. Cyan surfaces use glassText and glassHighlight.
        "textStrong": ink[98],
        "text": ink[96],
        "textSecondary": ink[88],
        "textMuted": tint[80],
        "textSubtle": tint[72],
        "textHint": scales["glacier"][72],
        "textOnFill": tint[94],
        "textOnFillMuted": tint[88],
        "iconMuted": scales["steel"][76],
        # Separators, outlines and interaction feedback.
        "divider": surface[28],
        "borderSubtle": tint[32],
        "border": tint[36],
        "borderStrong": tint[40],
        "borderActive": primary[44],
        "borderEmphasis": primary[52],
        "borderHover": primary[72],
        "focus": accent[92],
        # Saturated surfaces and decoration, from shadow to reflected light.
        "primaryShadow": primary[20],
        "primaryDeep": primary[26],
        "primaryShade": primary[32],
        "primary": primary[40],
        "primaryStrong": primary[44],
        "primaryBright": primary[52],
        "primaryHighlight": primary[80],
        "accentSurface": accent[24],
        "accentMuted": accent[40],
        "accent": accent[56],
        "accentBright": accent[76],
        "accentHighlight": accent[96],
        # Feedback pairs give indicators and text independent contrast.
        "info": accent[90],
        "success": scales["green"][88],
        "warning": scales["amber"][88],
        "danger": scales["red"][84],
        "signalInfo": scales["cyan"][76],
        "signalSuccess": scales["green"][84],
        "signalRetry": scales["amber"][76],
        "signalWarning": scales["yellow"][76],
        "signalDanger": scales["red"][72],
        "shadow": surface[12],
        "scrim": neutral[0],
        "reflection": neutral[100],
    }


def _terminal(scales: dict[str, dict[int, str]], ui: dict[str, str]) -> dict[str, str]:
    # ANSI slot names are part of the terminal protocol. Shell syntax and
    # cursor choices belong to the individual theme writers.
    colors = {
        "background": ui["surfaceInset"],
        "selection": ui["selection"],
        "separator": ui["borderEmphasis"],
        "black": scales["pearl"][26],
        "bright_black": scales["pearl"][68],
        "white": scales["pearl"][92],
        "bright_white": ui["textStrong"],
    }
    for name in HUES:
        colors[name] = scales[name][76]
        colors[f"bright_{name}"] = scales[name][88]
    return colors


def _build() -> dict[str, dict[str, str]]:
    scales = _scales()
    ui = _ui(scales)
    return {"terminal": _terminal(scales, ui), "ui": ui}


@cache
def _load() -> dict[str, dict[str, str]]:
    # Nix packages ship the compiled palette. A source checkout under uv
    # has no build products, so compute it once for that interpreter.
    return json.loads(PALETTE_PATH.read_text()) if PALETTE_PATH.is_file() else _build()


def palette() -> dict[str, str]:
    """Return a private copy for terminal config writers."""
    return _load()["terminal"].copy()


def ui_colors() -> Mapping[str, str]:
    """Read-only semantic roles, shared with GTK, QML and native templates."""
    return MappingProxyType(_load()["ui"])


@cache
def rgb(role: str) -> tuple[float, float, float]:
    red, green, blue = bytes.fromhex(_load()["ui"][role][1:])
    return red / 255, green / 255, blue / 255


if __name__ == "__main__":
    print(json.dumps(_build(), indent=2))
