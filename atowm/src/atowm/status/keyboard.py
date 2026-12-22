"""Sway keyboard layouts shared by the status menus and focused picker."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING
from xml.etree import ElementTree

from atowm.reading import Reading, Unavailable
from atowm.session import sway
from atowm.status.device import Device, Report
from atowm.ui import glyphs
from atowm.ui.bindings import Gtk
from atowm.ui.picker import ChoicePicker
from atowm.ui.widgets import ActionMenu, KeyHints, box, clipped_label, label

if TYPE_CHECKING:
    from atowm.keybindings import Keybindings
    from atowm.session.shell import Shell


@cache
def layout_codes() -> dict[str, str]:
    # Sway reports XKB group descriptions, not the underlying rules names.
    rules = ElementTree.parse(Path(__file__).with_name("evdev.xml"))
    codes = {}
    for layout in rules.findall("layoutList/layout"):
        code = layout.findtext("configItem/name", "").upper()
        for description in layout.iter("description"):
            if description.text and 1 < len(code) <= 3:
                codes[description.text] = code
    return codes


@dataclass(frozen=True)
class Layouts:
    names: tuple[str, ...]
    codes: tuple[str, ...]
    active: int | None

    @classmethod
    def read(cls) -> Layouts | None:
        names: tuple[str, ...] = ()
        active: set[int] = set()
        for device in sway.query("get_inputs"):
            groups = device.get("xkb_layout_names", [])
            # Media keys and temporary virtual keyboards often have one fixed group.
            if device.get("type") != "keyboard" or len(groups) < 2:
                continue
            current = tuple(name or f"Layout {i + 1}" for i, name in enumerate(groups))
            if names and names != current:
                raise ValueError("Keyboards have different layout lists.")
            names = current
            index = device.get("xkb_active_layout_index", -1)
            if not 0 <= index < len(names):
                raise ValueError("Unknown keyboard layout")
            active.add(index)
        if not names:
            return None
        codes = [layout_codes().get(name, "") for name in names]
        # Distinguish variants of the same layout and custom keymaps by position.
        labels = tuple(
            code if code and codes.count(code) == 1 else str(i + 1) for i, code in enumerate(codes)
        )
        return cls(names, labels, active.pop() if len(active) == 1 else None)


class Keyboard(Device[Layouts]):
    def __init__(self, pool: ThreadPoolExecutor, report: Report, *, nested: bool) -> None:
        super().__init__(
            pool,
            report,
            "keyboard layout",
            (lambda: None) if nested else Layouts.read,
            absent="No alternative layouts",
        )

    def select(self, index: int) -> None:
        if isinstance(self.current, Unavailable):
            return
        state = self.current.value
        if not 0 <= index < len(state.names):
            return
        target = replace(state, active=index)

        def switch() -> Layouts:
            # Never apply a stale index after a hotplug or keymap replacement.
            before = self.read()
            if not before or before.names != target.names:
                raise ValueError("Keyboard layouts changed. Choose again.")
            # An input event may still be queued when the user confirms a layout.
            if before.active == index:
                return before
            sway.command(f"input type:keyboard xkb_switch_layout {index}")
            if self.read() != target:
                raise ValueError("Sway did not confirm the keyboard layout.")
            return target

        self.submit(switch, target)


def layout_row(state: Layouts, index: int, tick: glyphs.Icon, limit: int) -> Gtk.Box:
    row = box(spacing=12)
    row.add(label(state.codes[index], "layoutCode"))
    row.pack_start(clipped_label(state.names[index], "targetName", limit), True, True, 0)
    row.add(tick)
    return row


class KeyboardButton(ActionMenu):
    def __init__(self, keys: Keybindings) -> None:
        super().__init__("Keyboard input", style="keyboard", direction=Gtk.ArrowType.DOWN)
        self.keys = keys
        self.menu.set_halign(Gtk.Align.END)
        self.set_can_focus(False)
        self.set_no_show_all(True)
        self.names: tuple[str, ...] = ()
        self.ticks: list[glyphs.Icon] = []

    def bind(self, device: Keyboard) -> None:
        self.device = device
        unsubscribe = device.subscribe(self.display)
        self.connect("destroy", lambda _: unsubscribe())

    def display(self, reading: Reading[Layouts]) -> None:
        if isinstance(reading, Unavailable):
            self.hide()
            return
        state = reading.value
        if state.names != self.names:
            if self.get_active():
                self.menu.deactivate()
            for child in self.menu.get_children():
                child.destroy()
            self.names = state.names
            self.ticks.clear()
            for index, name in enumerate(state.names):
                item = Gtk.MenuItem()
                tick = glyphs.Icon(glyphs.CHECK, 18)
                self.ticks.append(tick)
                item.add(layout_row(state, index, tick, 18))
                item.get_accessible().set_name(name)
                item.connect("activate", lambda _, i=index: self.device.select(i))
                self.menu.append(item)
                item.show_all()
        for index, (item, tick) in enumerate(zip(self.menu.get_children(), self.ticks, strict=True)):
            checked = state.active == index
            tick.set_opacity(1 if checked else 0)
            item.get_accessible().set_description("Active layout" if checked else "")
        active = state.active
        self.set_label(state.codes[active] if active is not None else "–")
        name = state.names[active] if active is not None else "Mixed layouts"
        hint = self.keys.hint("keyboard", f"Keyboard input · {name}")
        self.set_tooltip_text(hint)
        self.get_accessible().set_name(hint)
        self.show()


class KeyboardPicker(ChoicePicker):
    def __init__(self, ui: Shell) -> None:
        super().__init__(ui, "Keyboard input", "atowm-keyboard", 376)
        self.device = ui.system.keyboard
        self.ticks: list[glyphs.Icon] = []
        self.names: tuple[str, ...] = ()
        footer = box(spacing=12, style="actions")
        self.hints = KeyHints(clip=True)
        footer.pack_start(self.hints, True, True, 0)
        footer.add(KeyHints(("Esc", "Close")))
        self.body.add(footer)
        self.window.connect("set-focus", lambda _, focus: self.update_hints(focus))
        self.show(self.rows)
        unsubscribe = self.device.subscribe(self.display)
        self.window.connect("destroy", lambda _: unsubscribe())

    def update_hints(self, focus: Gtk.Widget | None) -> None:
        if focus == self.close:
            self.hints.set_hints(("Tab", "Layouts"), ("Enter", "Close"))
        elif self.names:
            self.hints.set_hints(("↑↓", "Select"), ("Enter", "Switch"))
        else:
            self.hints.set_hints()

    def display(self, reading: Reading[Layouts]) -> None:
        if isinstance(reading, Unavailable):
            self.names = ()
            self.ticks.clear()
            self.message.set_text(reading.message)
            self.message.set_tooltip_text(reading.message)
            self.rows.replace((), lambda widget: widget)
        else:
            state = reading.value
            if state.names != self.names:
                self.names = state.names
                self.ticks = [glyphs.Icon(glyphs.CHECK, 18) for _ in self.names]
                rows = [layout_row(state, i, tick, 26) for i, tick in enumerate(self.ticks)]
                self.rows.replace(rows, lambda widget: widget)
                self.rows.select(state.active or 0)
            for index, tick in enumerate(self.ticks):
                active = state.active == index
                tick.set_opacity(1 if active else 0)
                row = self.rows.get_row_at_index(index)
                if row:
                    row.get_accessible().set_description("Active layout" if active else "")
        self.update_hints(self.window.get_focus())
        self.refit()

    def choose(self, index: int) -> None:
        self.device.select(index)
        self.dismiss()
