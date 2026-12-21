"""GTK 3 styles shared by the desktop and standalone viewer."""

import tomllib
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

import gi

from atowm_common.colors import ui_colors

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk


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

NOTICE = NoticeStyle(**_theme["notice"])
VIGNETTE: list[list[float]] = _theme["vignette"]["stops"]


def load_style(screen: Gdk.Screen, stylesheet: Path) -> None:
    # Import by URI so GTK resolves artwork relative to each stylesheet.
    palette = "".join(f"@define-color {name} {color};\n" for name, color in ui_colors().items())
    actions = Path(__file__).with_name("actions.css")
    css = f'{palette}@import url("{stylesheet.as_uri()}");\n@import url("{actions.as_uri()}");'
    provider = Gtk.CssProvider()
    provider.load_from_data(css.encode())
    Gtk.StyleContext.add_provider_for_screen(screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)


def show_truncated(text: Gtk.Label, _x: int, _y: int, _keyboard: bool, tooltip: Gtk.Tooltip) -> bool:
    if not text.get_layout().is_ellipsized():
        return False
    tooltip.set_text(text.get_text())
    return True
