"""Frame-clock transitions that can reverse without resetting the current pose."""

from __future__ import annotations

from collections.abc import Callable

from atowm.model import Catalogue
from atowm.ui.bindings import Gdk, GLib, Gtk

# Milliseconds. Short feedback, layout changes and modal entrances share a cadence.
FEEDBACK = 110
RESIZE = 155
ENTER = 185
EXIT = 120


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
        if not duration:
            self.value = target
            self.draw(target)
            if done:
                done()
            return

        # A newly mapped surface can spend its whole entrance negotiating
        # layout. Only live surfaces should measure from the input event.
        clock = self.widget.get_frame_clock()
        first = GLib.get_monotonic_time() if clock and clock.get_frame_counter() >= 0 else None

        def frame(_: Gtk.Widget, clock: Gdk.FrameClock) -> bool:
            nonlocal first
            now = clock.get_frame_time()
            if first is None:
                first = now
            t = phase(now, first, first + duration)
            if t == 1:
                self.tick = None
            self.value = target if t == 1 else start + (target - start) * curve(t)
            self.draw(self.value)
            if t == 1 and done:
                done()
            return t < 1

        self.tick = self.widget.add_tick_callback(frame)
