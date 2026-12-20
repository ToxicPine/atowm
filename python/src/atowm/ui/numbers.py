"""Number a target without changing its layout or covering its center."""

from __future__ import annotations

import cairo

from atowm.ui.bindings import Gtk
from atowm.ui.widgets import label


class CornerNumber(Gtk.Overlay):
    def __init__(self, number: int, width: int, height: int, *, large: bool = False) -> None:
        super().__init__()
        self.width, self.height = width, height
        self.set_halign(Gtk.Align.END)
        self.set_valign(Gtk.Align.END)
        shade = Gtk.DrawingArea()
        shade.set_size_request(width, height)
        shade.connect("draw", self.vignette)
        self.add(shade)
        digit = label(str(number), "digit")
        digit.set_halign(Gtk.Align.END)
        digit.set_valign(Gtk.Align.END)
        digit.set_margin_end(13 if large else 11)
        digit.set_margin_bottom(8 if large else 3)
        if large:
            digit.get_style_context().add_class("large")
        self.add_overlay(digit)

    def vignette(self, area: Gtk.DrawingArea, cr: cairo.Context) -> bool:
        cr.scale(area.get_allocated_width(), area.get_allocated_height())
        shade = cairo.RadialGradient(1, 1, 0, 1, 1, 1)
        shade.add_color_stop_rgba(0, 0.028, 0.011, 0.024, 0.46)
        shade.add_color_stop_rgba(0.44, 0.038, 0.014, 0.028, 0.27)
        shade.add_color_stop_rgba(0.76, 0.046, 0.014, 0.028, 0.07)
        shade.add_color_stop_rgba(1, 0.046, 0.014, 0.028, 0)
        cr.set_source(shade)
        cr.paint()
        return False

    def over(self, row: Gtk.Widget) -> Gtk.Overlay:
        frame = Gtk.Overlay()
        frame.add(row)
        # Leave the row separator completely outside the painted area.
        self.set_margin_bottom(1)
        frame.add_overlay(self)
        return frame

    def place(self, canvas: Gtk.Fixed, right: int, bottom: int) -> None:
        canvas.put(self, max(0, right - self.width), max(0, bottom - self.height))
