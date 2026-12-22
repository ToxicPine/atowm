"""An optional session service can contribute one status to each output."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from atowm.keybindings import DEFAULTS, Keybindings
from atowm.status.capture import Source
from atowm.ui import glyphs
from atowm.ui.bindings import Gtk, Pango
from atowm.ui.widgets import label

type Shortcuts = tuple[str, tuple[tuple[str, str], ...]]
type Tone = Literal["muted", "pending", "live", "warning"]


@dataclass(frozen=True, slots=True)
class Status:
    label: str
    tooltip: str
    tone: Tone = "muted"
    sources: frozenset[Source] = frozenset()
    enabled: bool = False
    glyph: glyphs.Glyph | None = None


class StatusItem:
    """One instance per session. The bar owns the buttons and their lifetime."""

    shortcuts: Shortcuts | None = None

    def __init__(self, changed: Callable[[], None], keys: Keybindings = DEFAULTS) -> None:
        self.keys = keys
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
        self.row = Gtk.Box()
        self.caption = label("")
        # Leave the adjacent controls and clock intact on a narrow output.
        self.caption.set_ellipsize(Pango.EllipsizeMode.END)
        self.row.add(self.caption)
        self.icon: glyphs.Icon | None = None
        self.add(self.row)
        self.row.show()
        self.set_no_show_all(True)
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
        self.caption.set_text(status.label)
        self.caption.set_visible(bool(status.label))
        if status.glyph is not None:
            if self.icon is None:
                self.icon = glyphs.Icon(status.glyph)
                self.row.add(self.icon)
                self.icon.show()
            else:
                self.icon.display(status.glyph)
        elif self.icon is not None:
            self.icon.destroy()
            self.icon = None
        self.set_visible(bool(status.label) or self.icon is not None)
        self.set_tooltip_text(status.tooltip)
        self.get_accessible().set_name(status.tooltip)
        self.previous = status
