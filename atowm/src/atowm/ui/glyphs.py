"""Cairo glyphs in logical pixels. GTK owns foreground, state and opacity."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache, partial
from math import cos, pi, sin, tau
from typing import NamedTuple

import cairo
from atowm_common.colors import rgb

from atowm.theme.paint import path
from atowm.ui.bindings import Gdk, Gtk

# Leave room around 16px symbols for badges and glows. Buttons own their hit targets.
STATUS_GRID = 24
# The space between a status icon and a mark on top of it.
MARK_GAP = 1.1


class IconSize(NamedTuple):
    size: int
    width: int
    height: int
    scale: int


@dataclass(frozen=True, slots=True)
class Glyph:
    """A path and its optical stroke at the design size."""

    path: Callable[[cairo.Context], None]
    stroke: float = 2.2
    grid: int = 32
    cap: cairo.LineCap = cairo.LineCap.ROUND
    scale: float = 1.0

    @lru_cache(maxsize=128)
    def mask(self, bounds: IconSize, stroke: float | None = None) -> cairo.ImageSurface:
        """Share read-only alpha masks across widgets. GTK supplies the color at paint time."""
        size, width, height, scale = bounds
        surface = cairo.ImageSurface(cairo.FORMAT_A8, width * scale, height * scale)
        surface.set_device_scale(scale, scale)
        cr = cairo.Context(surface)
        cr.translate(width / 2, height / 2)
        zoom = size / self.grid * self.scale
        cr.scale(zoom, zoom)
        cr.set_line_width(self.stroke if stroke is None else stroke)
        if self.cap == cairo.LineCap.ROUND:
            cr.set_line_join(cairo.LineJoin.ROUND)
        cr.set_line_cap(self.cap)
        self.path(cr)
        cr.stroke()
        return surface


class Icon(Gtk.DrawingArea):
    def __init__(self, glyph: Glyph, size: int | None = None) -> None:
        super().__init__()
        self.glyph = glyph
        self.get_style_context().add_class("glyph")
        self.resize(size or glyph.grid)
        self.set_valign(Gtk.Align.CENTER)
        self.connect("draw", self.paint)

    def resize(self, size: int) -> None:
        self.size = size
        self.set_size_request(size, size)

    def display(self, glyph: Glyph) -> None:
        if self.glyph is not glyph:
            self.glyph = glyph
            self.queue_draw()

    def paint(self, _: Gtk.DrawingArea, cr: cairo.Context) -> None:
        width, height = self.get_allocated_width(), self.get_allocated_height()
        # Cache only the symbol, independent of its hit area. Native glyphs
        # follow half-pixel centers. Scaled controls snap to whole pixels.
        w = h = self.size + self.size % 2
        if self.size == self.glyph.grid:
            w += width % 2
            h += height % 2
        cr.save()
        cr.translate((width - w) // 2, (height - h) // 2)
        self.render(cr, IconSize(self.size, w, h, self.get_scale_factor()))
        cr.restore()

    def render(self, cr: cairo.Context, bounds: IconSize) -> None:
        Gdk.cairo_set_source_rgba(cr, self.get_style_context().get_color(self.get_state_flags()))
        cr.mask_surface(self.glyph.mask(bounds))


def cross(cr: cairo.Context, radius: float) -> None:
    for y in (-radius, radius):
        path(cr, ((-radius, y), (radius, -y)))


def _activity(cr: cairo.Context) -> None:
    # Static dashes avoid a frame callback per running task.
    for i in range(8):
        start = i * tau / 8
        cr.new_sub_path()
        cr.arc(0, 0, 5.5, start - tau / 26, start + tau / 26)


def _attention(cr: cairo.Context) -> None:
    cr.arc(0, 0, 5.5, 0, tau)
    path(cr, ((0, -2.6), (0, 0.3)))
    path(cr, ((0, 2.6), (0, 2.6)))


def _branch(cr: cairo.Context) -> None:
    path(cr, ((-3.5, -3), (-3.5, 3)))
    path(cr, ((-3.5, 2), (3.5, -1), (3.5, -3)))
    cr.stroke()
    for x, y in ((-3.5, -4.5), (3.5, -4.5), (-3.5, 4.5)):
        cr.arc(x, y, 1.5, 0, tau)
        cr.stroke()


def _pin(cr: cairo.Context) -> None:
    path(cr, ((2, -6), (6, -2), (4, -2), (1, 2), (1, 5), (-5, -1), (-2, -1), (2, -4)))
    cr.close_path()
    path(cr, ((-2, 2), (-6, 6)))


def _recover(cr: cairo.Context) -> None:
    path(cr, ((-5.5, -5), (-5.5, -1), (-1.5, -1)))
    cr.new_sub_path()
    cr.arc(0, 0, 5.6, pi + 0.18, 2.78 * pi)


def _mobile(cr: cairo.Context) -> None:
    for i in range(4):
        cr.rectangle(i * 7 - 12, 6 - i * 5, 3, 5 + i * 5)
    cr.fill()


def _wifi(cr: cairo.Context) -> None:
    cr.arc(0, 8, 1.8, 0, tau)
    cr.fill()
    for radius in (6.5, 11.5, 16.5):
        cr.new_sub_path()
        cr.arc(0, 8, radius, -pi * 0.75, -pi * 0.25)


def _power(cr: cairo.Context) -> None:
    cr.arc(0, 1, 10, -pi / 3, 4 * pi / 3)
    path(cr, ((0, -12), (0, 0)))


def _logout(cr: cairo.Context) -> None:
    path(cr, ((0, -10), (-10, -10), (-10, 10), (0, 10)))
    path(cr, ((-3, 0), (11, 0)))
    path(cr, ((6, -5), (11, 0), (6, 5)))


def _moon(cr: cairo.Context) -> None:
    cr.arc(0, 0, 10, 0.25, 1.5 * pi - 0.25)
    cr.arc_negative(6, -6, 9.25, 2.73, 1.16)
    cr.close_path()


def _sun(cr: cairo.Context) -> None:
    cr.arc(0, 0, 5, 0, tau)
    for i in range(8):
        x, y = cos(i * pi / 4), sin(i * pi / 4)
        path(cr, ((8.5 * x, 8.5 * y), (11.5 * x, 11.5 * y)))


def _speaker(cr: cairo.Context, *, muted: bool) -> None:
    path(cr, ((-11, -3.5), (-6.5, -3.5), (-1, -8.5), (-1, 8.5), (-6.5, 3.5), (-11, 3.5)))
    cr.close_path()
    if muted:
        cr.translate(7, 0)
        cross(cr, 3)
    else:
        for radius in (6, 11):
            cr.new_sub_path()
            cr.arc(-1, 0, radius, -0.73, 0.73)


def _signal(cr: cairo.Context, *, bars: int) -> None:
    for i, x in enumerate((-7, -3, 1, 5), start=1):
        cr.rectangle(x, 8 - 4 * i, 2, 4 * i)
        if i == bars:
            cr.fill()
    if bars < 4:
        # Only the dim bars are still in the path. Keep GTK's foreground color.
        cr.clip()
        cr.paint_with_alpha(0.21)


def _server(cr: cairo.Context, *, compact: bool = False) -> None:
    # Keep the trays on whole pixels at both the sidebar and top bar sizes.
    width, height, offset, light = (11, 4, 3.5, 1) if compact else (15, 5, 4, 2)
    for y in (-offset, offset):
        cr.rectangle(-width / 2, y - height / 2, width, height)
    cr.stroke()
    for y in (-offset, offset):
        cr.rectangle(-4 if compact else -5, y - light / 2, light, light)
    cr.fill()


def _sliders(cr: cairo.Context) -> None:
    for x, y in ((-3, -3.5), (3, 3.5)):
        path(cr, ((-7.5, y), (x - 2.5, y)))
        path(cr, ((x + 2.5, y), (7.5, y)))
        cr.new_sub_path()
        cr.arc(x, y, 2.3, 0, tau)


def _bell(cr: cairo.Context) -> None:
    path(cr, ((-7.25, 4), (-4.75, 0)))
    cr.arc(0, -2.5, 4.75, pi, tau)
    cr.line_to(4.75, 0)
    cr.line_to(7.25, 4)
    cr.close_path()
    cr.new_sub_path()
    cr.arc(0, 5.8, 1.6, 0.25, pi - 0.25)


def _screen(cr: cairo.Context) -> None:
    cr.rectangle(-7.25, -5.5, 14.5, 10)
    path(cr, ((-3.5, 6.8), (3.5, 6.8)))


def _camera(cr: cairo.Context) -> None:
    cr.rectangle(-7.25, -5.25, 9.5, 10.5)
    path(cr, ((3, -2), (7.25, -4.5), (7.25, 4.5), (3, 2)))


def _microphone(cr: cairo.Context, *, compact: bool = False) -> None:
    r, h, arc = (2, 3.5, 5) if compact else (2.5, 4, 5.5)
    cr.arc(0, -h, r, pi, tau)
    cr.arc(0, 0, r, 0, pi)
    cr.close_path()
    if compact:
        # Leave space for the mute cross beside the microphone.
        cr.move_to(arc, -0.5)
        cr.arc(0, 0, arc, 0, 0.06 * pi)
        cr.new_sub_path()
        cr.arc(0, 0, arc, 0.36 * pi, pi)
        cr.line_to(-arc, -0.5)
    else:
        cr.move_to(arc, -1)
        cr.arc(0, 0, arc, 0, pi)
        cr.line_to(-arc, -1)
    path(cr, ((0, arc), (0, h + 4)))


def _muted_mic(cr: cairo.Context) -> None:
    cr.translate(-2, -1)
    _microphone(cr, compact=True)
    cr.translate(7, 5.5)
    cross(cr, 2)


@contextmanager
def marked(cr: cairo.Context) -> Iterator[None]:
    """Draw an icon and its status marks. Each mark cuts a gap in the icon, not in the bar."""
    cr.push_group()
    yield
    cr.pop_group_to_source()
    cr.paint()


def draw_status_dot(cr: cairo.Context) -> None:
    """Mark something new at the top right of a status icon."""
    cr.set_source_rgb(*rgb("primaryHighlight"))
    cr.set_operator(cairo.Operator.DEST_OUT)
    cr.arc(5, -5, 3.1 + MARK_GAP, 0, tau)
    cr.fill()
    cr.set_operator(cairo.Operator.OVER)
    cr.arc(5, -5, 3.1, 0, tau)
    cr.fill()


def draw_status_slash(cr: cairo.Context) -> None:
    """Use the glyph's current color."""
    cr.save()
    cr.set_line_cap(cairo.LineCap.ROUND)
    cr.move_to(-8, -8)
    cr.line_to(8, 8)
    cr.set_operator(cairo.Operator.DEST_OUT)
    cr.set_line_width(1.8 + 2 * MARK_GAP)
    cr.stroke_preserve()
    cr.set_operator(cairo.Operator.OVER)
    cr.set_line_width(1.8)
    cr.stroke()
    cr.restore()


# The small status marks are drawn at their final optical weight.
CLOSE = Glyph(lambda cr: cross(cr, 5.5), 2.2, 16, cairo.LineCap.BUTT)
PIN = Glyph(_pin, 1.4, 16)
RECOVER = Glyph(_recover, 1.4, 16)
EXPAND = Glyph(lambda cr: path(cr, ((-4, -2), (0, 2), (4, -2))), 1.5, 14)
COLLAPSE = Glyph(lambda cr: path(cr, ((-4, 2), (0, -2), (4, 2))), 1.5, 14)
DEVICE = Glyph(partial(_server, compact=True), 1, 14)
BRANCH = Glyph(_branch, 1.25, 14, cairo.LineCap.BUTT)
WORK = {
    "complete": Glyph(lambda cr: path(cr, ((-4.5, 0), (-1.5, 3), (4.5, -3.5))), 2.25, 14),
    "running": Glyph(_activity, 2, 14, cairo.LineCap.BUTT),
    "attention": Glyph(_attention, 2, 14),
    "stopped": Glyph(lambda cr: cr.rectangle(-3.5, -3.5, 7, 7), 2, 14),
    "failed": Glyph(lambda cr: cross(cr, 3.5), 2, 14),
}
SIGNAL = tuple(Glyph(partial(_signal, bars=i), grid=STATUS_GRID) for i in range(5))
SERVER = Glyph(_server, 1.25, STATUS_GRID)
SLIDERS = Glyph(_sliders, 1.5, STATUS_GRID)
BELL = Glyph(_bell, 1.4, STATUS_GRID)
SCREEN = Glyph(_screen, 1.45, STATUS_GRID)
MIC = Glyph(_microphone, 1.45, STATUS_GRID)
CAMERA = Glyph(_camera, 1.45, STATUS_GRID)
CHEVRON = Glyph(lambda cr: path(cr, ((-4, -2), (0, 2), (4, -2))), 1.7, STATUS_GRID)
MUTED_MIC = Glyph(_muted_mic, 1.7, STATUS_GRID)
CHECK = Glyph(lambda cr: path(cr, ((-11, 0), (-4, 7), (11, -8))), 2.8)
BACK = Glyph(lambda cr: path(cr, ((5, -10), (-5, 0), (5, 10))), 3)
DOWN = Glyph(lambda cr: path(cr, ((-10, -5), (0, 5), (10, -5))), 3)
NEXT = Glyph(lambda cr: path(cr, ((-5, -10), (5, 0), (-5, 10))), 3)
MOBILE = Glyph(_mobile)
SUN = Glyph(_sun)
SOUND = Glyph(lambda cr: _speaker(cr, muted=False))
MUTED = Glyph(lambda cr: _speaker(cr, muted=True))
WIFI = Glyph(_wifi, scale=1.25)
POWER = Glyph(_power)
LOGOUT = Glyph(_logout)
MOON = Glyph(_moon, scale=1.25)
BLUETOOTH = Glyph(
    lambda cr: path(cr, ((-7, -6), (6, 5.5), (0, 11), (0, -11), (6, -5.5), (-7, 6))),
    scale=1.25,
)
