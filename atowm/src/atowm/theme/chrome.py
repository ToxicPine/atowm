"""Pixel-aligned metal edges shared by the desktop and its keyboard guide."""

from __future__ import annotations

import cairo
from atowm_common.colors import rgb

from atowm.theme import BAR_HEIGHT
from atowm.theme.paint import bevel, fill, line, path, plate, ramp
from atowm.ui.bindings import Gtk

RIM = 8
JOIN = 10
LIP = 5
GRIP_WIDTH = 22
GRIP_HEIGHT = 74
GRIP_INSET = 4  # Keep the full hit area behind the narrower face.
GRIP_SHOULDER = 20


# The palette is fixed for the session. Keep the repeating materials in
# logical pixels so the same patterns work at every output scale.
_BRUSH = ramp(
    4, (0, "surfaceRaised"), (0.25, "surface"), (0.5, "surface"), (1, "surfaceRaised"), repeat=True
)
_RIM = ramp(
    3,
    (0, "enamelDeep"),
    (0.28, "enamelEdge"),
    (0.52, "enamelRaised"),
    (1, "enamel"),
    diagonal=True,
    repeat=True,
)
_GRIP = ramp(4, (0, "glassDeep"), (0.34, "glassEdge"), (0.6, "glass"), (1, "glassDeep"), repeat=True)
_STEEL = ramp(BAR_HEIGHT, (0, "steelLight"), (0.43, "steel"), (0.57, "steelShade"), (1, "steelDeep"))
_SHOULDER = cairo.LinearGradient(0, 1, 0, -6)
_SHOULDER.add_color_stop_rgb(0, *rgb("enamelLight"))
_SHOULDER.add_color_stop_rgb(1, *rgb("enamelEdge"))


def topbar(widget: Gtk.Widget, cr: cairo.Context) -> None:
    """Continue the same graphite strip behind the first section's cut corner."""
    width = widget.get_allocated_width()
    fill(cr, _STEEL, 0, 0, width, BAR_HEIGHT)
    fill(cr, "steelEdge", 0, BAR_HEIGHT - 2, width, 1)
    fill(cr, "shadow", 0, BAR_HEIGHT - 1, width, 1)


def menu_row(widget: Gtk.Widget, cr: cairo.Context) -> None:
    """Carry the strip's dark lower edge on, below its engraved line."""
    width = widget.get_allocated_width()
    fill(cr, "steelDeep", 0, 0, width, BAR_HEIGHT)
    fill(cr, "steelEdge", 0, BAR_HEIGHT - 2, width, 1)
    fill(cr, "shadow", 0, BAR_HEIGHT - 1, width, 1)


def rail(widget: Gtk.Widget, cr: cairo.Context) -> None:
    w, h = widget.get_allocated_width(), widget.get_allocated_height()
    _, top, right, bottom = cr.clip_extents()
    if top < BAR_HEIGHT:
        topbar(widget, cr)
    if bottom <= BAR_HEIGHT:
        return
    fill(cr, _BRUSH, 0, BAR_HEIGHT, w - RIM, h - BAR_HEIGHT)
    if right <= w - RIM:
        return
    cr.save()
    cr.translate(w - RIM, 0)
    fill(cr, "shadow", 0, BAR_HEIGHT, RIM, h - BAR_HEIGHT)
    fill(cr, _RIM, 1, BAR_HEIGHT, RIM - 2, h - BAR_HEIGHT)
    cr.restore()
    fill(cr, "enamelEdge", w - 2, BAR_HEIGHT, 1, h - BAR_HEIGHT)


def _join(cr: cairo.Context, x: int, y: int, gap: int | None, *, upper: bool) -> None:
    """Turn into the ribbed rail only when both bevels fit between headers."""
    cr.save()
    cr.translate(x, y)
    if not upper:
        cr.scale(1, -1)
    light = _SHOULDER if upper else "enamelEdge"
    if gap is not None and gap < 2 * JOIN:
        bevel(cr, light, (-x, 1.5), (RIM - 2, 1.5))
        if upper:
            bevel(cr, "glassLight", (-x, 4), (RIM - 2, 4), width=2)
        cr.restore()
        return
    # Mirror the bevel, but keep the cut parallel to the ribs on both sides.
    left, right = (-4, -JOIN) if upper else (-JOIN, -4)
    path(cr, ((-x, 0), (0, 0), (0, left), (6, right), (6, 6), (-x, 6)))
    cr.clip()
    fill(cr, "enamelDeep", 1, -JOIN, RIM - 3, JOIN)
    bevel(cr, light, (-x, 1.5), (-1.5, 1.5), (1.5, -1.5), (1.5, -JOIN))
    if upper:
        bevel(cr, "glassLight", (-x, 4), (-0.5, 4), (4, -0.5), (4, -JOIN), width=2)
    cr.restore()


def band(
    cr: cairo.Context,
    w: int,
    h: int,
    *,
    above: int | None,
    below: int | None,
    hover: bool,
    count_inset: int,
) -> None:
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
    first = above is None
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
        _join(cr, inner, 0, above, upper=True)
    _join(cr, inner, h, below, upper=False)
    # The upper trim occupies 6px and the lower trim 3px. Leave 2px of
    # exposed metal on either side of the count's three-pixel outline.
    y1, y2 = 6 + 3.5, h - 3 - 3.5
    cr.translate(-count_inset, 0)
    plate(
        cr,
        "canvasInset",
        "enamelEdge",
        (w - 49, y1),
        (w - 20, y1),
        (w - 16.5, y1 + 3.5),
        (w - 16.5, y2 - 3.5),
        (w - 20, y2),
        (w - 49, y2),
        (w - 52.5, y2 - 3.5),
        (w - 52.5, y1 + 3.5),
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


def footer_trim(widget: Gtk.Widget, cr: cairo.Context) -> None:
    """Stop both strokes at the inner edge of the ribbed rail."""
    width = widget.get_allocated_width()
    bevel(cr, "enamelLight", (0, 1.5), (width, 1.5))
    bevel(cr, "glassLight", (0, 4), (width, 4), width=2)


def hints(widget: Gtk.Widget, cr: cairo.Context, notched: bool) -> None:
    w, h = widget.get_allocated_width(), widget.get_allocated_height()
    edge = ramp(h, (0, "accentBright"), (0.18, "glassEdge"), (0.85, "glassEdge"), (1, "accent"))
    right, corner = (w - 2.5, 6) if notched else (w - 1.5, 7)
    notch = ()
    if notched:
        # Keep the notch parallel to the tab even if font metrics change.
        inset = (h - GRIP_HEIGHT) / 2 + GRIP_SHOULDER - 1
        x = w - 16.5 + GRIP_INSET
        notch = ((x, inset), (x, h - inset))
    plate(
        cr,
        "glass",
        edge,
        (1.5, 7),
        (7, 1.5),
        (w - 7, 1.5),
        (right, corner),
        *notch,
        (right, h - corner),
        (w - 7, h - 1.5),
        (7, h - 1.5),
        (1.5, h - 7),
        outline=True,
    )
    line(cr, "glassLight", (1.5, 7), (7, 1.5), (w - 7, 1.5), (right, corner))


def grip(widget: Gtk.Widget, cr: cairo.Context, collapsed: bool) -> None:
    w, h = widget.get_allocated_width(), widget.get_allocated_height()
    if collapsed:
        cr.translate(w, 0)
        cr.scale(-1, 1)
    cr.translate(GRIP_INSET, 0)
    w -= GRIP_INSET
    shoulder = GRIP_SHOULDER + 1.5
    hot = bool(widget.get_state_flags() & Gtk.StateFlags.PRELIGHT)
    plate(
        cr,
        "enamelRaised",
        "primaryHighlight" if hot else "enamelLight",
        (w, 1.5),
        (w - 5, 1.5),
        (1.5, shoulder),
        (1.5, h - shoulder),
        (w - 5, h - 1.5),
        (w, h - 1.5),
        outline=True,
    )
    cr.save()
    inner = shoulder + 1
    path(cr, ((w, 5), (w - 4, 5), (4, inner), (4, h - inner), (w - 4, h - 5), (w, h - 5)))
    cr.close_path()
    cr.set_source_rgb(*rgb("shadow"))
    cr.set_line_width(3)
    cr.stroke_preserve()
    cr.clip()
    fill(cr, _GRIP, 0, 0, w, h)
    cr.restore()
    cr.translate((w + 4) / 2, h / 2)
    wedge(cr, hot)


def wedge(cr: cairo.Context, hot: bool) -> None:
    """Share vertices between the lit face, lower bevel and right facet."""
    tip, top, bottom = (-4, 0), (3, -6.5), (3, 6.5)
    left, upper, lower = (-2, 0), (1.8, -4), (1.8, 4)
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
