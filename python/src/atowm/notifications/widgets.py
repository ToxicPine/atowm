"""Common typography and input handling for the preview stack and inbox."""

from __future__ import annotations

import time

from atowm.notifications.feed import Notice
from atowm.ui.bindings import Gdk, Gtk
from atowm.ui.widgets import optical_label


def one_line(text: str) -> str:
    return " ".join(text.split())


class NoticeHeader(Gtk.Box):
    """Align the prompt, upper-case source and timestamp by their actual ink."""

    def __init__(self, *, preview: bool = False) -> None:
        super().__init__(spacing=7 if preview else 6)
        if preview:
            self.add(optical_label("»", "prompt"))
        self.source = optical_label("", "source", 1 if preview else 35)
        self.timestamp = optical_label("", "time")
        self.pack_start(self.source, True, True, 0)
        self.add(self.timestamp)

    def update(self, item: Notice) -> None:
        source = one_line(item.source).upper()
        self.source.set_text(source)
        self.timestamp.set_text(time.strftime("%H:%M", time.localtime(item.stamp)))


class NoticeScroll:
    """Accumulate trackpad fractions and count each physical wheel notch once."""

    def __init__(self) -> None:
        self.delta = 0.0
        self.wheel_time: int | None = None

    def step(self, event: Gdk.EventScroll) -> int:
        if event.direction in (Gdk.ScrollDirection.UP, Gdk.ScrollDirection.DOWN):
            # GTK 3 may also deliver a smooth event for this wheel notch.
            self.wheel_time = event.time
            self.delta = 0.0
            return 1 if event.direction == Gdk.ScrollDirection.DOWN else -1
        if event.direction != Gdk.ScrollDirection.SMOOTH or event.time == self.wheel_time:
            return 0
        self.delta += event.delta_y
        step = int(self.delta)
        self.delta -= step
        return step
