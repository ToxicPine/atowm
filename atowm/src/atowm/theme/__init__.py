"""Shared greeter and desktop styles, loaded once per session."""

import tomllib
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

import cairo
from atowm_common.colors import rgb, ui_colors

from atowm.ui.bindings import Gdk, Gtk


@dataclass(frozen=True)
class NoticeStyle:
    width: int
    height: int
    gauge_steps: int
    top: int
    right: int
    shadow_left: int
    shadow_bottom: int
    gap: int
    slide: int
    reveal_ms: int
    typing_ms: int
    typing_limit: int


with files("atowm_common").joinpath("ui.toml").open("rb") as source:
    _theme = tomllib.load(source)

BAR_HEIGHT = 30
COLORS = ui_colors()
NOTICE = NoticeStyle(**_theme["notice"])
_VIGNETTE: list[list[float]] = _theme["vignette"]["stops"]


def corner_shade(cr: cairo.Context, *, bottom: bool = False, strength: float = 1.0) -> None:
    """Paint a normalized corner gradient into the caller's scaled rectangle."""
    y = float(bottom)
    shade = cairo.RadialGradient(1, y, 0, 1, y, 1)
    for radius, opacity in _VIGNETTE:
        shade.add_color_stop_rgba(radius, *rgb("scrim"), strength * opacity)
    cr.set_source(shade)
    cr.paint()


def load_theme() -> None:
    screen = Gdk.Screen.get_default()
    if screen is None:
        raise RuntimeError("No display available")
    # Import by URI so GTK resolves artwork relative to the stylesheet.
    palette = "".join(f"@define-color {name} {color};\n" for name, color in COLORS.items())
    stylesheet = Path(__file__).with_name("style.css").as_uri()
    provider = Gtk.CssProvider()
    provider.load_from_data(f'{palette}@import url("{stylesheet}");'.encode())
    Gtk.StyleContext.add_provider_for_screen(screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
