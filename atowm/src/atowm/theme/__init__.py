"""Shared greeter and desktop styles, loaded once per session."""

from pathlib import Path

import cairo
from atowm_common.colors import rgb, ui_colors
from atowm_common.gtk import NOTICE as NOTICE
from atowm_common.gtk import VIGNETTE, load_style

from atowm.ui.bindings import Gdk

BAR_HEIGHT = 30
COLORS = ui_colors()


def corner_shade(cr: cairo.Context, *, bottom: bool = False, strength: float = 1.0) -> None:
    """Paint a normalized corner gradient into the caller's scaled rectangle."""
    y = float(bottom)
    shade = cairo.RadialGradient(1, y, 0, 1, y, 1)
    for radius, opacity in VIGNETTE:
        shade.add_color_stop_rgba(radius, *rgb("scrim"), strength * opacity)
    cr.set_source(shade)
    cr.paint()


def load_theme() -> None:
    screen = Gdk.Screen.get_default()
    if screen is None:
        raise RuntimeError("No display available")
    load_style(screen, Path(__file__).with_name("style.css"))
