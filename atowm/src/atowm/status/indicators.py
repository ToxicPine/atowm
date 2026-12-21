"""Capture indicators and shared, asynchronous microphone and camera controls."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from math import tau

import cairo
from atowm_common.colors import rgb

from atowm.model import Catalogue
from atowm.status.capture import Source
from atowm.status.devices import device_state
from atowm.ui import glyphs
from atowm.ui.bindings import GLib, Gtk
from atowm.ui.motion import FEEDBACK, Transition, enabled
from atowm.ui.shortcuts import DEVICES
from atowm.ui.widgets import set_class

INDICATORS = {
    Source.SCREEN: rgb("signalDanger"),
    Source.MIC: rgb("signalWarning"),
    Source.CAMERA: rgb("signalSuccess"),
}


class CaptureControl:
    """One state per device across outputs. Only GTK's thread publishes changes."""

    def __init__(
        self,
        source: Source,
        pool: ThreadPoolExecutor,
        changed: Callable[[], None],
        report_error: Callable[[str, str], object],
    ) -> None:
        self.source = source
        self.pool = pool
        self.changed = changed
        self.report_error = report_error
        self.enabled: bool | None = None
        self.pending: Future[bool | None] | None = None
        self.target: bool | None = None

    def refresh(self) -> None:
        if self.pending is None:
            self.request(None)

    @property
    def ready(self) -> bool:
        return self.enabled is not None and self.target is None

    def toggle(self) -> None:
        if self.ready:
            self.request(not self.enabled)
            self.changed()

    def request(self, target: bool | None) -> None:
        self.pending = self.pool.submit(device_state, self.source, target)
        self.target = target
        self.pending.add_done_callback(lambda f: GLib.idle_add(self.finish, f))

    def finish(self, result: Future[bool | None]) -> None:
        if result is not self.pending:
            return  # A click superseded this poll.
        self.pending = None
        target, self.target = self.target, None
        state = result.result()
        if target is not None or state != self.enabled:
            self.enabled = state
            self.changed()
        if target is not None and state != target:
            if state is None:
                detail = "The system could not verify the device state."
            elif self.source == Source.MIC:
                detail = "The microphone is still unmuted." if state else "The microphone is still muted."
            else:
                detail = "Cameras are still enabled." if state else "Cameras are still disabled."
            self.report_error(f"Could not confirm {self.source.lower()} change", detail)

    def action(self) -> str:
        if self.target is not None:
            return "Updating…"
        if self.enabled is None:
            return "Control unavailable"
        if self.source == Source.MIC:
            return "Mute default microphone" if self.enabled else "Unmute default microphone"
        return "Disable PipeWire cameras" if self.enabled else "Enable PipeWire cameras"


class Lamp(Gtk.DrawingArea):
    def __init__(self, source: Source, catalogue: Catalogue, control: CaptureControl | None) -> None:
        super().__init__()
        self.source = source
        self.catalogue = catalogue
        self.control = control
        self.button: Gtk.Button | None = None
        if control is not None:
            self.button = Gtk.Button()
            self.button.set_can_focus(False)
            self.button.add(self)
            self.button.connect("clicked", lambda _: control.toggle())
        self.active = False
        self.off = False
        self.set_size_request(30, 24)
        self.transition = Transition(self, lambda _: self.queue_draw())
        self.connect("draw", self.draw_icon)
        self.update(False, False)

    def update(self, active: bool, available: bool) -> None:
        status = "Active" if active else "Inactive" if available else "PipeWire unavailable"
        description = f"{self.source} · {status}"
        target = self.button or self
        if self.button and self.control:
            # A different input can keep recording while the default is muted.
            self.button.set_sensitive(self.control.ready)
            action = self.control.action()
            if self.control.ready:
                action += f"  ·  {DEVICES[self.source][0]}"
            description = f"{action}\n{description}"
            off = self.control.enabled is False
            if self.off != off:
                self.off = off
                self.queue_draw()
        if target.get_tooltip_text() != description:
            target.set_tooltip_text(description)
            target.get_accessible().set_name(description)
        if active != self.active:
            self.active = active
            set_class(target, "live", active)
            self.transition.play(float(active), FEEDBACK if enabled(self.catalogue) else 0)

    def draw_icon(self, widget: Gtk.DrawingArea, cr: cairo.Context) -> None:
        cr.translate(widget.get_allocated_width() // 2, widget.get_allocated_height() // 2)
        cr.set_line_join(cairo.LineJoin.ROUND)
        cr.set_line_cap(cairo.LineCap.ROUND)
        if self.source == Source.SCREEN:
            glyphs.screen(cr)
        elif self.source == Source.MIC:
            glyphs.microphone(cr)
        else:
            glyphs.camera(cr)

        level = self.transition.value
        color = INDICATORS[self.source]
        if level:
            for width, opacity in ((9, 0.045), (5, 0.12), (3, 0.21)):
                cr.set_line_width(width)
                cr.set_source_rgba(*color, opacity * level)
                cr.stroke_preserve()
        cr.set_line_width(1.45)
        cr.set_source_rgb(*(a + (b - a) * level for a, b in zip(rgb("iconMuted"), color, strict=True)))
        cr.stroke()
        if self.source == Source.SCREEN:
            cr.arc(0, -0.5, 2.2, 0, tau)
            cr.fill()
        elif self.off:
            glyphs.draw_status_slash(cr)
