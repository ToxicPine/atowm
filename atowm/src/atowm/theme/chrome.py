"""Pixel-aligned metal edges shared by the desktop and its keyboard guide."""

from __future__ import annotations

import cairo
from atowm_common.colors import rgb

from atowm.theme import BAR_HEIGHT
from atowm.theme.paint import bevel, fill, line, path, plate, ramp
from atowm.ui.bindings import Gtk

RIM = 8
LIP = 5
GRIP_WIDTH = 22
GRIP_HEIGHT = 74


def _ribs(cr: cairo.Context, width: int, height: int, *, diagonal: bool) -> None:
    if diagonal:
        pattern = ramp(
            3,
            (0, "enamelDeep"),
            (0.28, "enamelEdge"),
            (0.52, "enamelRaised"),
            (1, "enamel"),
            diagonal=True,
        )
    else:
        pattern = ramp(4, (0, "glassDeep"), (0.34, "glassEdge"), (0.6, "glass"), (1, "glassDeep"))
    pattern.set_extend(cairo.Extend.REPEAT)
    fill(cr, pattern, 0, 0, width, height)


def topbar(widget: Gtk.Widget, cr: cairo.Context) -> None:
    """Continue the same graphite strip behind the first section's cut corner."""
    width = widget.get_allocated_width()
    steel = ramp(BAR_HEIGHT, (0, "steelLight"), (0.43, "steel"), (0.57, "steelShade"), (1, "steelDeep"))
    fill(cr, steel, 0, 0, width, BAR_HEIGHT)
    fill(cr, "steelEdge", 0, BAR_HEIGHT - 2, width, 1)
    fill(cr, "shadow", 0, BAR_HEIGHT - 1, width, 1)


def rail(widget: Gtk.Widget, cr: cairo.Context) -> None:
    w, h = widget.get_allocated_width(), widget.get_allocated_height()
    brush = ramp(4, (0, "surfaceRaised"), (0.25, "surface"), (0.5, "surface"), (1, "surfaceRaised"))
    brush.set_extend(cairo.Extend.REPEAT)
    fill(cr, brush, 0, 0, w, h)
    topbar(widget, cr)
    cr.save()
    cr.translate(w - RIM, 0)
    fill(cr, "shadow", 0, BAR_HEIGHT, RIM, h)
    cr.rectangle(1, BAR_HEIGHT, RIM - 2, h)
    cr.clip()
    _ribs(cr, RIM, h, diagonal=True)
    cr.restore()
    fill(cr, "enamelEdge", w - 2, BAR_HEIGHT, 1, h)


def _join(cr: cairo.Context, x: int, y: int, *, upper: bool) -> None:
    """Turn both ends of the band into the same inner rail bevel."""
    cr.save()
    cr.translate(x, y)
    if not upper:
        cr.scale(1, -1)
    # Mirror the bevel, but keep the cut parallel to the ribs on both sides.
    left, right = (-4, -10) if upper else (-10, -4)
    path(cr, ((-x, 0), (0, 0), (0, left), (6, right), (6, 6), (-x, 6)))
    cr.clip()
    fill(cr, "enamelDeep", 1, -10, RIM - 3, 10)
    light = cairo.LinearGradient(0, 1, 0, -6)
    light.add_color_stop_rgb(0, *rgb("enamelLight" if upper else "enamelEdge"))
    light.add_color_stop_rgb(1, *rgb("enamelEdge"))
    bevel(cr, light, (-x, 1.5), (-1.5, 1.5), (1.5, -1.5), (1.5, -10))
    if upper:
        bevel(cr, "glassLight", (-x, 4), (-0.5, 4), (4, -0.5), (4, -10), width=2)
    cr.restore()


def band(cr: cairo.Context, w: int, h: int, *, first: bool, hover: bool) -> None:
    """The paired strokes follow the shoulder to the inner edge of the divider."""
    metal = ramp(
        h,
        (0, "enamelDeep"),
        (0.18, "enamel"),
        (0.44, "enamelRaised"),
        (0.78, "enamel"),
        (1, "enamelDeep"),
    )
    inner = w - RIM
    turn = w - 17
    top = ((turn, 0), (w - 2, 15)) if first else ((w - 2, 0),)
    outline = ((0, 0), *top, (w - 2, h), (0, h))
    path(cr, outline)
    cr.set_source(metal)
    cr.fill()
    if hover:
        path(cr, outline)
        cr.set_source_rgba(*rgb("primaryHighlight"), 0.12)
        cr.fill()
    if first:
        # One continuous mitre avoids overlapping stroke caps at the corner.
        rim = cairo.LinearGradient(w - 6, 0, w - 1.5, 0)
        rim.add_color_stop_rgb(0, *rgb("enamelLight"))
        rim.add_color_stop_rgb(1, *rgb("enamelEdge"))
        bevel(cr, rim, (0, 1.5), (turn, 1.5), (w - 1.5, 17), (w - 1.5, h))
        cr.save()
        cr.rectangle(0, 0, w - 2, h)
        cr.clip()
        bevel(cr, "glassLight", (0, 4), (turn - 1, 4), (w, 22), width=2)
        cr.restore()
    else:
        _join(cr, inner, 0, upper=True)
    _join(cr, inner, h, upper=False)
    plate(
        cr,
        "canvasInset",
        "enamelEdge",
        (w - 49, 9.5),
        (w - 20, 9.5),
        (w - 16.5, 13),
        (w - 16.5, h - 8),
        (w - 20, h - 4.5),
        (w - 49, h - 4.5),
        (w - 52.5, h - 8),
        (w - 52.5, 13),
        outline=True,
    )


def selection_corner(widget: Gtk.Widget, cr: cairo.Context) -> None:
    """Continue the selected row's top glint parallel to the header mitre."""
    cr.translate(widget.get_allocated_width(), 0)
    path(cr, ((-4, 0), (0, 0), (0, 4)))
    cr.set_source_rgb(*rgb("shadow"))
    cr.fill()
    line(cr, "glassLight", (-4, 0.5), (-3, 0.5), (0, 3.5))


def fold(widget: Gtk.Widget, cr: cairo.Context, header: Gtk.ToggleButton) -> None:
    cr.translate(widget.get_allocated_width() / 2, widget.get_allocated_height() / 2)
    if header.get_active():
        path(cr, ((-4, -2), (4, -2), (0, 3)))
    else:
        path(cr, ((-2, -4), (3, 0), (-2, 4)))
    cr.set_source_rgb(*rgb("glassText"))
    cr.fill()


def hints(widget: Gtk.Widget, cr: cairo.Context) -> None:
    w, h = widget.get_allocated_width(), widget.get_allocated_height()
    edge = ramp(h, (0, "accentBright"), (0.18, "glassEdge"), (0.85, "glassEdge"), (1, "accent"))
    # Keep the notch parallel to the tab even if font metrics change.
    inset = (h - GRIP_HEIGHT) / 2 + 15
    plate(
        cr,
        "glass",
        edge,
        (1.5, 7),
        (7, 1.5),
        (w - 7, 1.5),
        (w - 2.5, 6),
        (w - 16.5, inset),
        (w - 16.5, h - inset),
        (w - 2.5, h - 6),
        (w - 7, h - 1.5),
        (7, h - 1.5),
        (1.5, h - 7),
        outline=True,
    )
    line(cr, "glassLight", (1.5, 7), (7, 1.5), (w - 7, 1.5), (w - 2.5, 6))


def grip(widget: Gtk.Widget, cr: cairo.Context, collapsed: bool) -> None:
    w, h = widget.get_allocated_width(), widget.get_allocated_height()
    if collapsed:
        cr.translate(w, 0)
        cr.scale(-1, 1)
    hot = bool(widget.get_state_flags() & Gtk.StateFlags.PRELIGHT)
    plate(
        cr,
        "enamelRaised",
        "primaryHighlight" if hot else "enamelLight",
        (w, 1.5),
        (w - 5, 1.5),
        (1.5, 17),
        (1.5, h - 17),
        (w - 5, h - 1.5),
        (w, h - 1.5),
        outline=True,
    )
    cr.save()
    path(cr, ((w, 5), (w - 4, 5), (4, 19), (4, h - 19), (w - 4, h - 5), (w, h - 5)))
    cr.close_path()
    cr.set_source_rgb(*rgb("shadow"))
    cr.set_line_width(3)
    cr.stroke_preserve()
    cr.clip()
    _ribs(cr, w, h, diagonal=False)
    cr.restore()
    cr.translate((w + 4) / 2, h / 2)
    wedge(cr, hot)


def wedge(cr: cairo.Context, hot: bool) -> None:
    """Share vertices between the lit face, lower bevel and right facet."""
    tip, top, bottom = (-5, 0), (4, -6.5), (4, 6.5)
    left, upper, lower = (-2.6, 0), (2.5, -4), (2.5, 4)
    plate(cr, "glassDeep", "shadow", tip, top, bottom)
    for color, points in (
        ("reflection", (tip, top, upper, left)),
        ("glassEdge", (top, bottom, lower, upper)),
        ("accentMuted", (tip, left, lower, bottom)),
        ("reflection" if hot else "accentHighlight", (left, upper, lower)),
    ):
        path(cr, points)
        cr.set_source_rgb(*rgb(color))
        cr.fill()
