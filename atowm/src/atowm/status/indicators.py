"""Capture indicators and shared, asynchronous microphone and camera controls."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from math import tau

import cairo
from atowm_common.colors import rgb

from atowm.keybindings import Keybindings
from atowm.model import Catalogue
from atowm.reading import Unavailable
from atowm.status.capture import Source
from atowm.status.device import Device, Report
from atowm.ui import glyphs
from atowm.ui.bindings import Gtk
from atowm.ui.motion import FEEDBACK, Transition, enabled
from atowm.ui.widgets import set_class

INDICATORS = {
    Source.SCREEN: (glyphs.SCREEN, rgb("signalDanger")),
    Source.MIC: (glyphs.MIC, rgb("signalWarning")),
    Source.CAMERA: (glyphs.CAMERA, rgb("signalSuccess")),
}


class CaptureControl(Device[bool]):
    """Keep the previous slash until the privacy change is confirmed."""

    def __init__(
        self,
        source: Source,
        pool: ThreadPoolExecutor,
        report: Report,
        operation: Callable[[bool | None], bool | None],
    ) -> None:
        self.source, self.operation = source, operation
        self.no_input = False
        super().__init__(
            pool,
            report,
            source.lower(),
            lambda: None if self.no_input else self.operation(None),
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
            self.submit(lambda: self.operation(target), target)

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


class Lamp(glyphs.Icon):
    def __init__(
        self, source: Source, catalogue: Catalogue, control: CaptureControl | None, keys: Keybindings
    ) -> None:
        glyph, self.color = INDICATORS[source]
        super().__init__(glyph)
        self.source = source
        self.keys = keys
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
        self.set_size_request(30, self.size)
        self.transition = Transition(self, lambda _: self.queue_draw())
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
                action = self.keys.hint(self.source.lower(), action)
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

    def render(self, cr: cairo.Context, bounds: glyphs.IconSize) -> None:
        level = self.transition.value
        color = self.color
        if level:
            for width, opacity in ((9, 0.045), (5, 0.12), (3, 0.21)):
                cr.set_source_rgba(*color, opacity * level)
                cr.mask_surface(self.glyph.mask(bounds, width))
        with glyphs.marked(cr):
            cr.set_source_rgb(
                *(a + (b - a) * level for a, b in zip(rgb("iconMuted"), color, strict=True))
            )
            cr.mask_surface(self.glyph.mask(bounds))
            cr.translate(bounds.width / 2, bounds.height / 2)
            if self.source == Source.SCREEN:
                cr.arc(0, -0.5, 2.2, 0, tau)
                cr.fill()
            elif self.off:
                glyphs.draw_status_slash(cr)
