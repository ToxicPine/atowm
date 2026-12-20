"""An optional session service can contribute one status to each output."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

import cairo

from atowm.status.capture import Source
from atowm.ui.bindings import Gtk

type Shortcuts = tuple[str, tuple[tuple[str, str], ...]]
type Tone = Literal["muted", "pending", "live", "warning"]


@dataclass(frozen=True, slots=True)
class Status:
    label: str
    tooltip: str
    tone: Tone = "muted"
    sources: frozenset[Source] = frozenset()
    enabled: bool = False
    draw_icon: Callable[[Gtk.DrawingArea, cairo.Context], None] | None = None


class StatusItem:
    """One instance per session. The bar owns the buttons and their lifetime."""

    shortcuts: Shortcuts | None = None

    def __init__(self, changed: Callable[[], None]) -> None:
        self.changed = changed
        self.status = Status("Offline", "Service unavailable")

    def publish(self, status: Status) -> None:
        if self.status != status:
            self.status = status
            self.changed()

    def activate(self) -> None:
        """Optional action when the status is clicked."""

    def reload(self) -> None:
        """Restore runtime bindings after a Sway configuration reload."""

    def stop(self) -> None:
        """Release session resources."""


class StatusButton(Gtk.Button):
    def __init__(self, item: StatusItem) -> None:
        super().__init__()
        self.item = item
        self.previous: Status | None = None
        self.get_style_context().add_class("statusItem")
        self.set_can_focus(False)
        self.set_always_show_image(True)
        self.set_image_position(Gtk.PositionType.RIGHT)
        self.connect("clicked", lambda _: item.activate())
        self.refresh()

    def refresh(self) -> None:
        status = self.item.status
        if self.previous == status:
            return
        context = self.get_style_context()
        if self.previous:
            context.remove_class(self.previous.tone)
        context.add_class(status.tone)
        self.set_sensitive(status.enabled)
        self.set_label(status.label)
        if not self.previous or self.previous.draw_icon != status.draw_icon:
            icon = None
            if status.draw_icon:
                icon = Gtk.DrawingArea()
                icon.set_size_request(16, 16)
                icon.set_valign(Gtk.Align.CENTER)
                icon.set_margin_start(4)
                icon.connect("draw", status.draw_icon)
            self.set_image(icon)
        self.set_tooltip_text(status.tooltip)
        self.get_accessible().set_name(status.tooltip)
        self.previous = status
