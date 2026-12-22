"""Number a target without changing its layout or covering its center."""

from __future__ import annotations

import cairo

from atowm.theme import corner_shade
from atowm.ui.bindings import Gtk
from atowm.ui.widgets import label


class CornerNumber(Gtk.Overlay):
    def __init__(self, number: str, width: int, height: int, *, large: bool = False) -> None:
        super().__init__()
        digit = self.digit = label(number, "digit")
        if large:
            digit.get_style_context().add_class("large")
        if len(number) > 1:
            digit.show()
            width = max(width, digit.get_preferred_width()[1] + 24)
        self.width, self.height = width, height
        self.set_halign(Gtk.Align.END)
        self.set_valign(Gtk.Align.END)
        shade = Gtk.DrawingArea()
        shade.set_size_request(width, height)
        shade.connect("draw", self.vignette)
        self.add(shade)
        digit.set_halign(Gtk.Align.END)
        digit.set_valign(Gtk.Align.END)
        digit.set_margin_end(13 if large else 11)
        digit.set_margin_bottom(8 if large else 3)
        self.add_overlay(digit)

    def vignette(self, area: Gtk.DrawingArea, cr: cairo.Context) -> bool:
        cr.save()
        cr.scale(area.get_allocated_width(), area.get_allocated_height())
        corner_shade(cr, bottom=True, strength=0.56)
        cr.restore()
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
