"""OKLCH colors for the desktop and its terminal palette."""

from __future__ import annotations

from math import cos, radians, sin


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


def accent(index: int) -> str:
    # Rotate by the golden angle, starting at the rail's usual cyan.
    return oklch(0.84, 0.072, 195 - 137.508 * index)
