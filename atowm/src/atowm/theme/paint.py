"""Small Cairo primitives using the same semantic roles as the GTK stylesheets."""

from __future__ import annotations

import cairo
from atowm_common.colors import rgb

Point = tuple[float, float]
Paint = str | cairo.Pattern


def _source(cr: cairo.Context, paint: Paint) -> None:
    if isinstance(paint, str):
        cr.set_source_rgb(*rgb(paint))
    else:
        cr.set_source(paint)


def ramp(height: int, *stops: tuple[float, str], diagonal: bool = False) -> cairo.LinearGradient:
    gradient = cairo.LinearGradient(0, 0, height if diagonal else 0, height)
    for y, role in stops:
        gradient.add_color_stop_rgb(y, *rgb(role))
    return gradient


def path(cr: cairo.Context, points: tuple[Point, ...]) -> None:
    cr.move_to(*points[0])
    for point in points[1:]:
        cr.line_to(*point)


def line(cr: cairo.Context, paint: Paint, *points: Point, width: float = 1) -> None:
    path(cr, points)
    _source(cr, paint)
    cr.set_line_width(width)
    cr.stroke()


def bevel(cr: cairo.Context, highlight: Paint, *points: Point, width: float = 1) -> None:
    """Keep one pixel of shadow along each side of the highlight."""
    line(cr, "shadow", *points, width=width + 2)
    line(cr, highlight, *points, width=width)


def plate(cr: cairo.Context, face: Paint, edge: Paint, *points: Point, outline: bool = False) -> None:
    path(cr, points)
    cr.close_path()
    if outline:
        _source(cr, "shadow")
        cr.set_line_width(3)
        cr.stroke_preserve()
    _source(cr, face)
    cr.fill_preserve()
    _source(cr, edge)
    cr.set_line_width(1)
    cr.stroke()


def fill(cr: cairo.Context, paint: Paint, x: int, y: int, w: int, h: int) -> None:
    _source(cr, paint)
    cr.rectangle(x, y, w, h)
    cr.fill()
