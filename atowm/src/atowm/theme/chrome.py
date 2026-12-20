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
    # Fade the ribs to the same dark enamel as the ends of the band before
    # the two angled bevels arrive. Keep the outer keyline continuous.
    shoulder = cairo.LinearGradient(0, -28, 0, h + 20)
    for t, opacity in ((0, 0), (0.12, 0.18), (0.26, 1), (0.76, 1), (0.92, 0.2), (1, 0)):
        shoulder.add_color_stop_rgba(t, *rgb("enamelDeep"), opacity)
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
    shoulder_light = cairo.LinearGradient(shoulder - 1, 0, w - 1.5, 0)
    shoulder_light.add_color_stop_rgb(0, *rgb("enamelLight"))
    shoulder_light.add_color_stop_rgb(1, *rgb("enamelEdge"))
    bevel(cr, shoulder_light, (0, 1.5), (turn, 1.5), (w - 1.5, tip + 1.5))
    bevel(cr, "enamelEdge", (0, h - 1.5), (shoulder, h - 1.5), (w - 1.5, h + 5))
    # Parallel mitres keep the cyan fillet a constant width through the turn.
    bend = turn - 2 if first else turn + 2
    end = 19 if first else -9
    inset: tuple[Point, ...] = ((0, 4.5), (bend, 4.5), (w - 4.5 if first else w - 1.5, end))
    if first:
        inset += ((w - 4.5, h - 5), (w - 9, h - 0.5))
        bevel(cr, "glassLight", *inset)
    else:
        glint = cairo.LinearGradient(w - 13, 0, w - 1.5, 0)
        glint.add_color_stop_rgb(0, *rgb("glassLight"))
        glint.add_color_stop_rgb(0.8, *rgb("enamelEdge"))
        glint.add_color_stop_rgb(1, *rgb("enamelDeep"))
        bevel(cr, glint, *inset)
    line(cr, "enamelEdge", (w - 1.5, tip + 1), (w - 1.5, h + 6))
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
