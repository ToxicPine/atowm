"""Frame-clock transitions that can reverse without resetting the current pose."""

from __future__ import annotations

from collections.abc import Callable

from atowm.model import Catalogue
from atowm.ui.bindings import Gdk, Gtk


def enabled(catalogue: Catalogue) -> bool:
    settings = Gtk.Settings.get_default()
    return (
        settings is not None
        and bool(settings.get_property("gtk-enable-animations"))
        and catalogue.appearance.get("motion", True)
    )


def phase(value: float, start: float, end: float) -> float:
    """Progress through one interval of a shared timeline."""
    return max(0.0, min(1.0, (value - start) / (end - start)))


def ease_out(t: float) -> float:
    return 1 - (1 - t) ** 3


def ease_in(t: float) -> float:
    return t * (0.4 + 0.6 * t)


def ease_in_out(t: float) -> float:
    return t * t * (3 - 2 * t)


class Transition:
    def __init__(
        self, widget: Gtk.Widget, draw: Callable[[float], None], *, initial: float = 0.0
    ) -> None:
        self.widget, self.draw = widget, draw
        self.value = initial
        self.tick: int | None = None
        widget.connect("destroy", self.stop)

    def stop(self, *_: object) -> None:
        if self.tick is not None:
            self.widget.remove_tick_callback(self.tick)
            self.tick = None

    def play(
        self,
        target: float,
        milliseconds: int,
        done: Callable[[], None] | None = None,
        *,
        curve: Callable[[float], float] = ease_out,
    ) -> None:
        self.stop()
        start = self.value
        # Shorten a reversal proportionally. Pixel and stack distances take at most one duration.
        duration = milliseconds * 1000 * min(1.0, abs(target - start))
        first: int | None = None

        def frame(_: Gtk.Widget | None, clock: Gdk.FrameClock | None) -> bool:
            nonlocal first
            now = clock.get_frame_time() if clock else 0
            if first is None:
                first = now
            t = min(1, (now - first) / duration) if duration else 1
            self.value = target if t == 1 else start + (target - start) * curve(t)
            self.draw(self.value)
            if t < 1:
                return True
            self.tick = None
            if done:
                done()
            return False

        if duration:
            self.tick = self.widget.add_tick_callback(frame)
        else:
            frame(None, None)
