"""Pixel-aligned metal edges shared by the desktop and its keyboard guide."""

from __future__ import annotations

import cairo
from atowm_common.colors import rgb

from atowm.theme import BAR_HEIGHT
from atowm.theme.paint import Point, bevel, fill, line, path, plate, ramp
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


def _join(cr: cairo.Context, w: int, h: int, first: bool) -> None:
    # Let the ribs disappear gradually into each shoulder. The outer keyline
    # remains unbroken from the first chamfer to the grip.
    shoulder = cairo.LinearGradient(0, -28, 0, h + 20)
    for t, opacity in ((0, 0), (0.19, 0.8), (0.35, 1), (0.74, 1), (0.85, 0.74), (1, 0)):
        shoulder.add_color_stop_rgba(t, *rgb("enamelRaised"), opacity)
    start = h if first else -28
    fill(cr, shoulder, w - RIM + 1, start, RIM - 3, h + 20 - start)


def band(cr: cairo.Context, w: int, h: int, *, first: bool, hover: bool) -> None:
    """A single folded edge runs through the count plate and into the divider."""
    metal = ramp(
        h,
        (0, "enamelDeep"),
        (0.18, "enamel"),
        (0.44, "enamelRaised"),
        (0.78, "enamel"),
        (1, "enamelDeep"),
    )
    turn = w - 17
    # The return follows the slope of the ribs. Both outlines terminate on the
    # same outer edge, so there is no vertical splice alongside the count.
    tip = 15 if first else -15
    shoulder = w - RIM
    outline = (
        (0, 0.5),
        (turn, 0.5),
        (w - 1.5, tip + 0.5),
        (w - 1.5, h + 6),
        (shoulder, h - 0.5),
        (0, h - 0.5),
    )
    _join(cr, w, h, first)
    plate(cr, metal, "shadow", *outline)
    if hover:
        path(cr, outline)
        cr.set_source_rgba(*rgb("primaryHighlight"), 0.12)
        cr.fill()
    bevel(cr, "enamelLight", (0, 1.5), (turn, 1.5), (w - 1.5, tip + 1.5))
    bevel(cr, "enamelEdge", (0, h - 1.5), (shoulder, h - 1.5), (w - 1.5, h + 5))
    line(cr, "enamelEdge", (w - 1.5, tip + 1), (w - 1.5, h + 6))
    # Parallel mitres keep the cyan fillet a constant width through the turn.
    bend = turn - 2 if first else turn + 2
    end = 19 if first else -9
    inset: tuple[Point, ...] = ((0, 4.5), (bend, 4.5), (w - 4.5 if first else w - 1.5, end))
    if first:
        inset += ((w - 4.5, h - 5), (w - 9, h - 0.5))
        bevel(cr, "glassLight", *inset)
    else:
        glint = cairo.LinearGradient(w - 11, 0, w - 1, 0)
        glint.add_color_stop_rgb(0, *rgb("glassLight"))
        glint.add_color_stop_rgb(1, *rgb("enamelEdge"))
        bevel(cr, glint, *inset)
    # Turn both the highlight and its dark backing around the count pocket.
    bevel(
        cr,
        "enamelEdge",
        (0, 7.5),
        (w - 60, 7.5),
        (w - 56.5, 11),
        (w - 56.5, h - 7),
        (w - 51, h - 1.5),
        (shoulder, h - 1.5),
    )
    plate(
        cr,
        "canvasInset",
        "enamelEdge",
        (w - 49, 9.5),
        (w - 20, 9.5),
        (w - 16.5, 13),
        (w - 16.5, h - 4.5),
        (w - 49, h - 4.5),
        (w - 52.5, h - 8),
        (w - 52.5, 13),
        outline=True,
    )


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
    hot = widget.get_state_flags() & Gtk.StateFlags.PRELIGHT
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
    cr.translate(w - 6, h / 2)
    plate(cr, "reflection" if hot else "accentHighlight", "glassDeep", (-10, 0), (0, -7), (0, 7))
    line(cr, "reflection", (-9, 0), (-0.5, -6))
    line(cr, "glassLight", (-9, 1), (-0.5, 7), (-0.5, -5))
