"""Status and control icons, in logical pixels around the origin."""

from math import cos, pi, sin, tau

import cairo
from atowm_common.colors import rgb

from atowm.ui.bindings import Gtk


def draw_status_slash(cr: cairo.Context) -> None:
    """Separate the neutral slash from the underlying top-bar glyph."""
    cr.save()
    cr.set_line_cap(cairo.LineCap.ROUND)
    cr.move_to(-8, -8)
    cr.line_to(8, 8)
    cr.set_line_width(4)
    cr.set_source_rgb(*rgb("canvas"))
    cr.stroke_preserve()
    cr.set_line_width(1.8)
    cr.set_source_rgb(*rgb("iconMuted"))
    cr.stroke()
    cr.restore()


class Icon(Gtk.DrawingArea):
    def __init__(self, name: str, size: int = 32) -> None:
        super().__init__()
        self.get_style_context().add_class("controlIcon")
        self.icon = name
        self.set_size_request(size, size)
        self.size = size
        self.set_valign(Gtk.Align.CENTER)
        self.connect("draw", self.draw_icon)

    def draw_icon(self, widget: Gtk.DrawingArea, cr: cairo.Context) -> None:
        cr.translate(widget.get_allocated_width() // 2, widget.get_allocated_height() // 2)
        color = widget.get_style_context().get_color(widget.get_state_flags())
        cr.set_source_rgba(color.red, color.green, color.blue, color.alpha)
        cr.set_line_join(cairo.LineJoin.ROUND)
        cr.set_line_cap(cairo.LineCap.ROUND)
        cr.scale(self.size / 32, self.size / 32)
        cr.set_line_width(2.2)
        if self.icon in ("wifi", "bluetooth", "moon"):
            cr.scale(1.25, 1.25)
        match self.icon:
            case "check":
                cr.set_line_width(2.8)
                cr.move_to(-11, 0)
                cr.line_to(-4, 7)
                cr.line_to(11, -8)
            case "back" | "next":
                cr.set_line_width(3)
                sign = 1 if self.icon == "next" else -1
                cr.move_to(-5 * sign, -10)
                cr.line_to(5 * sign, 0)
                cr.line_to(-5 * sign, 10)
            case "mobile":
                for i in range(4):
                    cr.rectangle(i * 7 - 12, 6 - i * 5, 3, 5 + i * 5)
                cr.fill()
            case "wifi":
                cr.arc(0, 8, 1.8, 0, tau)
                cr.fill()
                for radius in (6.5, 11.5, 16.5):
                    cr.new_sub_path()
                    cr.arc(0, 8, radius, -pi * 0.75, -pi * 0.25)
            case "bluetooth":
                cr.move_to(-7, -6)
                cr.line_to(6, 5.5)
                cr.line_to(0, 11)
                cr.line_to(0, -11)
                cr.line_to(6, -5.5)
                cr.line_to(-7, 6)
            case "moon":
                cr.arc(0, 0, 10, 0.25, 1.5 * pi - 0.25)
                cr.arc_negative(6, -6, 9.25, 2.73, 1.16)
                cr.close_path()
            case "sun":
                cr.arc(0, 0, 5, 0, tau)
                for i in range(8):
                    x, y = cos(i * pi / 4), sin(i * pi / 4)
                    cr.move_to(8.5 * x, 8.5 * y)
                    cr.line_to(11.5 * x, 11.5 * y)
            case "sound" | "muted":
                cr.move_to(-11, -3.5)
                cr.line_to(-6.5, -3.5)
                cr.line_to(-1, -8.5)
                cr.line_to(-1, 8.5)
                cr.line_to(-6.5, 3.5)
                cr.line_to(-11, 3.5)
                cr.close_path()
                if self.icon == "muted":
                    cr.move_to(4, -3)
                    cr.line_to(10, 3)
                    cr.move_to(4, 3)
                    cr.line_to(10, -3)
                else:
                    for radius in (6, 11):
                        cr.new_sub_path()
                        cr.arc(-1, 0, radius, -0.73, 0.73)
        cr.stroke()
