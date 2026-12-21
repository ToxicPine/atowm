"""Common typography and input handling for the preview stack and inbox."""

from __future__ import annotations

import time

import cairo

from atowm.notifications.feed import Notice
from atowm.ui.bindings import Gtk
from atowm.ui.widgets import box, optical_label


def one_line(text: str) -> str:
    return " ".join(text.split())


def _draw_leader(widget: Gtk.Box, cr: cairo.Context) -> bool:
    # Center whole seven-pixel slashes, even with a proportional fallback font.
    width = widget.get_allocated_width()
    extra = width % 7
    Gtk.render_background(
        widget.get_style_context(), cr, extra // 2, 0, width - extra, widget.get_allocated_height()
    )
    return True


class NoticeHeader(Gtk.Box):
    """Align the upper-case source and timestamp by their actual ink."""

    def __init__(self, *, preview: bool = False) -> None:
        super().__init__(spacing=9 if preview else 6)
        self.source = optical_label("", "source", 30 if preview else 35)
        self.timestamp = optical_label("", "time")
        self.pack_start(self.source, not preview, True, 0)
        if preview:
            leader = box(style="leader")
            leader.connect("draw", _draw_leader)
            self.pack_start(leader, True, True, 0)
        self.add(self.timestamp)

    def update(self, item: Notice) -> None:
        source = one_line(item.source).upper()
        self.source.set_text(source)
        self.timestamp.set_text(time.strftime("%H:%M", time.localtime(item.stamp)))
