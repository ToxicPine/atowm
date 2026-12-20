"""OKLCH colors for the desktop and its terminal palette."""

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


# ANSI order. The red and cyan anchors echo the sidebar and active stripe.
HUES = {"red": 16, "green": 155, "yellow": 77, "blue": 248, "magenta": 339, "cyan": 195}
ANSI = ("black", *HUES, "white")
WINE = 355
ROSE = HUES["red"] - 8
PALETTE_PATH = Path(__file__).with_name("palette.json")


@cache
def accent(index: int) -> str:
    # Rotate by the golden angle, starting at the rail's usual cyan.
    return oklch(0.84, 0.072, HUES["cyan"] - 137.508 * index)


def _terminal() -> dict[str, str]:
    colors = {
        "background": oklch(0.165, 0.018, WINE),
        "selection": oklch(0.38, 0.135, 14),
        "separator": oklch(0.54, 0.080, 10),
        "black": oklch(0.26, 0.025, WINE),
        "bright_black": oklch(0.66, 0.038, WINE),
        "white": oklch(0.91, 0.019, 12),
        "bright_white": oklch(0.98, 0.009, 15),
    }
    for name, hue in HUES.items():
        colors[name] = oklch(0.76, 0.15, hue)
        colors[f"bright_{name}"] = oklch(0.87, 0.09, hue)
    return colors


def _red(lightness: float) -> str:
    # Ease chroma down at either end of the ramp to avoid clipped highlights.
    chroma = min(0.35 * lightness, 0.17, 0.55 * (1 - lightness))
    return oklch(lightness, chroma, HUES["red"])


def _wine(lightness: float) -> str:
    # The dark surfaces are cooler and less saturated than the controls.
    hue = WINE + 65 * (lightness - 0.2)
    return oklch(lightness, 0.2 * lightness, hue)


def _trim(lightness: float) -> str:
    # Between the saturated red controls and the quieter panel surfaces.
    return oklch(lightness, 0.26 * lightness, ROSE)


def _graphite(lightness: float) -> str:
    return oklch(lightness, 0.06 * lightness, WINE - 30)


def _ui() -> dict[str, str]:
    cyan = HUES["cyan"]
    mint = HUES["green"] + 10
    amber = HUES["yellow"] - 8
    return {
        # Type, focus and shared surfaces.
        "text": oklch(0.974, 0.014, 46),
        "heading": oklch(0.983, 0.010, 46),
        "label": oklch(0.94, 0.030, ROSE),
        "detail": oklch(0.86, 0.030, ROSE),
        "muted": oklch(0.76, 0.058, ROSE),
        "subtle": oklch(0.71, 0.060, ROSE),
        "selectedText": oklch(0.86, 0.055, ROSE),
        "focus": oklch(0.917, 0.093, cyan + 5),
        "hint": oklch(0.90, 0.073, cyan),
        "glint": oklch(0.96, 0.05, cyan),
        "accent": oklch(0.77, 0.095, cyan),
        "accentDark": oklch(0.55, 0.08, cyan),
        "warning": oklch(0.84, 0.115, amber - 9),
        "complete": oklch(0.85, 0.075, mint),
        "failed": oklch(0.79, 0.13, HUES["red"] + 10),
        "glassDark": oklch(0.25, 0.04, cyan + 20),
        "glassMid": oklch(0.40, 0.06, cyan + 15),
        "canvas": _graphite(0.195),
        "field": _graphite(0.16),
        "inset": oklch(0.17, 0.020, 350),
        "panel": oklch(0.183, 0.031, WINE),
        "surface": oklch(0.20, 0.032, WINE),
        "raised": _wine(0.22),
        "texture": _wine(0.24),
        "shadow": _wine(0.13),
        "selection": _red(0.42),
        "frame": _trim(0.435),
        "desktopEdge": _wine(0.358),
        "divider": _wine(0.28),
        "control": _trim(0.45),
        "hover": _red(0.75),
        # Buttons, section headings and window chrome share one red scale.
        "primaryTop": _red(0.585),
        "primaryLight": _red(0.455),
        "primaryDark": _red(0.395),
        "primaryBase": _red(0.325),
        "secondaryTop": _wine(0.35),
        "secondaryLight": _wine(0.265),
        "secondaryBase": _wine(0.20),
        "bandShadow": _red(0.21),
        "bandLight": _red(0.36),
        "bandBase": _red(0.265),
        "selectedBase": _trim(0.245),
        "inactive": _trim(0.285),
        "inactiveFrame": _trim(0.375),
        "idleFrame": _trim(0.323),
        "activeFrame": oklch(0.456, 0.136, HUES["red"]),
        # Status strip, indicators and notifications.
        "barTop": _graphite(0.245),
        "barLight": _graphite(0.225),
        "barDark": _graphite(0.205),
        "barBase": _graphite(0.193),
        "icon": oklch(0.59, 0.025, WINE),
        "recording": _red(0.68),
        "microphone": oklch(0.83, 0.155, HUES["yellow"]),
        "camera": oklch(0.86, 0.16, mint),
        "frameBright": _red(0.53),
        "noticeHover": _red(0.71),
        "rim": _red(0.64),
        "highlight": _red(0.79),
        "noticeTop": oklch(0.295, 0.088, ROSE),
        "noticeBase": oklch(0.176, 0.025, 351),
        "track": _trim(0.32),
        "urgent": oklch(0.875, 0.095, amber),
        "urgentStart": oklch(0.53, 0.14, HUES["red"] + 15),
        "urgentEnd": oklch(0.86, 0.105, amber),
    }


def _build() -> dict[str, dict[str, str]]:
    return {"terminal": _terminal(), "ui": _ui()}


@cache
def _load() -> dict[str, dict[str, str]]:
    # Nix packages ship the compiled palette. A source checkout under uv
    # has no build products, so compute it once for that interpreter.
    return json.loads(PALETTE_PATH.read_text()) if PALETTE_PATH.is_file() else _build()


def palette() -> dict[str, str]:
    """Return a private copy for terminal config writers."""
    return _load()["terminal"].copy()


def ui_colors() -> Mapping[str, str]:
    return MappingProxyType(_load()["ui"])


@cache
def rgb(role: str) -> tuple[float, float, float]:
    red, green, blue = bytes.fromhex(_load()["ui"][role][1:])
    return red / 255, green / 255, blue / 255


if __name__ == "__main__":
    print(json.dumps(_build(), indent=2))
