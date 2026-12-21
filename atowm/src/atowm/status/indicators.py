"""Capture indicators and shared, asynchronous microphone and camera controls."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from math import tau

import cairo
from atowm_common.colors import rgb

from atowm.model import Catalogue
from atowm.reading import Unavailable
from atowm.status.capture import Source
from atowm.status.device import Device, Report
from atowm.status.devices import device_state
from atowm.ui import glyphs
from atowm.ui.bindings import Gtk
from atowm.ui.motion import FEEDBACK, Transition, enabled
from atowm.ui.shortcuts import DEVICES
from atowm.ui.widgets import set_class

INDICATORS = {
    Source.SCREEN: rgb("signalDanger"),
    Source.MIC: rgb("signalWarning"),
    Source.CAMERA: rgb("signalSuccess"),
}


class CaptureControl(Device[bool]):
    """Keep the previous slash until the privacy change is confirmed."""

    def __init__(self, source: Source, pool: ThreadPoolExecutor, report: Report) -> None:
        self.source = source
        self.no_input = False
        super().__init__(
            pool,
            report,
            source.lower(),
            lambda: None if self.no_input else device_state(source, None),
            absent="Camera service missing" if source == Source.CAMERA else "No microphone",
        )

    @property
    def enabled(self) -> bool | None:
        return None if isinstance(self.confirmed, Unavailable) else self.confirmed.value

    @property
    def ready(self) -> bool:
        return self.enabled is not None and not self.writing

    def toggle(self) -> None:
        if isinstance(self.current, Unavailable):
            # A keyboard shortcut can reach a disabled control.
            self.report(f"Could not change {self.name}", self.current.message)
        elif self.ready:
            target = not self.enabled
            self.submit(lambda: device_state(self.source, target), target)

    def confirmed_write(self, value: bool) -> bool:
        if not isinstance(self.current, Unavailable) and value != self.current.value:
            if self.source == Source.MIC:
                raise ValueError(
                    "The microphone is still unmuted." if value else "The microphone is still muted."
                )
            raise ValueError("Cameras are still enabled." if value else "Cameras are still disabled.")
        return True

    def action(self) -> str:
        if self.writing:
            return "Updating…"
        if isinstance(self.current, Unavailable):
            return self.current.message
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
        self.update(False, "Checking…")

    def update(self, active: bool, issue: str) -> None:
        status = "Active" if active else issue or "Inactive"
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
