"""Check the rendered stylesheets with GTK's CSS parser and real Adwaita widgets."""

import json
import sys
from pathlib import Path

import gi

gi.require_versions({"Gtk": "4.0", "Adw": "1", "Gdk": "4.0"})
from gi.repository import Adw, Gdk, Gtk

Adw.init()
display = Gdk.Display.get_default()
palette, theme, base, waterfall = sys.argv[1:]
colors = json.loads(Path(palette).read_text())["ui"]


def apply(path: str) -> Gtk.CssProvider:
    css = Gtk.CssProvider()
    errors = []
    css.connect("parsing-error", lambda _, section, error: errors.append(str(error)))
    css.load_from_path(path)
    assert not errors, (path, errors)
    Gtk.StyleContext.add_provider_for_display(display, css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    return css


def editor_ink(*, command: bool = False) -> Gdk.RGBA:
    window = Gtk.Window()
    if command:
        window.add_css_class("command")
    field = Gtk.TextView()
    window.set_child(field)
    color = field.get_color()
    window.destroy()
    return color


ink = Gdk.RGBA()
assert ink.parse(colors["text"])
manager = Adw.StyleManager.get_default()
manager.set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)
original = editor_ink()
standalone = apply(theme)
assert editor_ink().equal(ink)
Gtk.StyleContext.remove_provider_for_display(display, standalone)
apply(base)
apply(waterfall)
assert editor_ink().equal(original)
for scheme in (Adw.ColorScheme.FORCE_LIGHT, Adw.ColorScheme.FORCE_DARK):
    manager.set_color_scheme(scheme)
    assert editor_ink(command=True).equal(ink)
