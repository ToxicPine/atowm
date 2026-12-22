"""Choose a system power profile from the battery button."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from atowm.reading import Reading, Unavailable
from atowm.status.dbus import PROPERTIES, call
from atowm.status.device import Device, Report
from atowm.ui import glyphs
from atowm.ui.bindings import Gdk, GLib, Gtk
from atowm.ui.overlay import Overlay, Results
from atowm.ui.picker import PickerRows
from atowm.ui.widgets import box, clipped_label, label, selection_index

if TYPE_CHECKING:
    from atowm.session.shell import Shell

SERVICE = "org.freedesktop.UPower.PowerProfiles"
PATH = "/org/freedesktop/UPower/PowerProfiles"


@dataclass(frozen=True)
class Profiles:
    active: str
    available: tuple[str, ...]


def profiles(mode: str | None = None) -> Profiles:
    if mode is not None:
        args = GLib.Variant("(ssv)", (SERVICE, "ActiveProfile", GLib.Variant("s", mode)))
        call(SERVICE, PATH, PROPERTIES, "Set", args, "()", timeout_ms=5000)
    try:
        state = read_profiles()
    except GLib.Error:
        if mode is None:
            raise
        # The write succeeded. Retry only the read before reporting a failure.
        state = read_profiles()
    if mode is not None and mode != state.active:
        raise ValueError("The system did not confirm the new power mode.")
    return state


def read_profiles(*, activate: bool = False) -> Profiles:
    query = GLib.Variant("(s)", (SERVICE,))
    (props,) = call(
        SERVICE, PATH, PROPERTIES, "GetAll", query, "(a{sv})", timeout_ms=3000, activate=activate
    ).unpack()
    active = props.get("ActiveProfile")
    available = tuple(dict.fromkeys(p["Profile"] for p in props.get("Profiles", ()) if p.get("Profile")))
    if active not in available:
        raise ValueError("No available power mode is active.")
    return Profiles(active, available)


class PowerProfiles(Device[Profiles]):
    def __init__(self, pool: ThreadPoolExecutor, report: Report) -> None:
        self.first_read = True
        super().__init__(pool, report, "power mode", self.discover)

    def discover(self) -> Profiles:
        # Module-only installs can rely on initial activation. Never restart
        # an intentionally stopped daemon during a later refresh.
        if self.first_read:
            self.first_read = False
            return read_profiles(activate=True)
        return profiles()

    def select(self, mode: str) -> None:
        if isinstance(self.current, Unavailable):
            return
        state = self.current.value
        if mode in state.available and mode != state.active:
            self.submit(lambda: profiles(mode), replace(state, active=mode))


class PowerMode(Overlay):
    def __init__(self, ui: Shell, monitor: Gdk.Monitor | None) -> None:
        super().__init__(ui, "Power mode", "atowm-power", 334, ui.clear_prompt, monitor)
        self.scroll = Results(ui.catalogue)
        self.rows = PickerRows(self.scroll)
        self.rows.set_can_focus(True)
        self.rows.set_activate_on_single_click(True)
        self.rows.connect("row-activated", lambda _, row: self.choose(row.get_index()))
        self.message = label("Checking…", "emptyState", 30)
        self.message.set_size_request(-1, 40)
        self.message.show()
        self.rows.set_placeholder(self.message)
        fields = box(True, style="fields")
        fields.add(self.scroll)
        self.body.add(fields)
        self.active = ""
        self.ticks: dict[str, glyphs.Icon] = {}
        self.page_size = 1
        self.device = ui.system.power
        self.show(self.rows)
        self.window.set_focus_visible(monitor is None)
        unsubscribe = self.device.subscribe(self.display)
        self.window.connect("destroy", lambda _: unsubscribe())

    def notify_error(self, title: str, detail: str) -> None:
        self.error_id = self.ui.notifications.error(
            title, detail, self.error_id, transient=True, dialog=self.window
        )

    def rebuild(self, modes: tuple[str, ...]) -> None:
        contents = []
        self.ticks.clear()
        theme = Gtk.IconTheme.get_default()
        for mode in modes:
            title = mode.replace("-", " ").replace("_", " ").title()
            icon = f"power-profile-{mode}-symbolic"
            if not theme.has_icon(icon):
                icon = "battery-symbolic"
            content = box(spacing=12)
            content.add(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON))
            content.pack_start(clipped_label(title, "targetName", 22), True, True, 0)
            self.ticks[mode] = glyphs.Icon(glyphs.CHECK, 18)
            content.add(self.ticks[mode])
            contents.append(content)
        self.rows.replace(contents, lambda widget: widget)
        self.refit()

    def refit(self) -> None:
        super().refit()
        self.page_size = self.rows.fit(self.scroll.height_limit(self.window, self.body))

    def display(self, reading: Reading[Profiles]) -> None:
        if isinstance(reading, Unavailable):
            self.message.set_text(reading.message)
            self.message.set_tooltip_text(reading.message)
            self.active = ""
            if self.ticks:
                self.rebuild(())
            return
        state = reading.value
        changed = state.available != tuple(self.ticks)
        if changed:
            self.rebuild(state.available)
        if changed or state.active != self.active:
            self.mark(state.active)

    def mark(self, mode: str) -> None:
        self.active = mode
        for index, (name, tick) in enumerate(self.ticks.items()):
            tick.set_opacity(1 if name == mode else 0)
            row = self.rows.get_row_at_index(index)
            if row:
                row.get_accessible().set_description("Active power mode" if name == mode else "")
            if name == mode:
                self.rows.select(index)

    def choose(self, index: int) -> None:
        self.device.select(tuple(self.ticks)[index])

    def key(self, win: Gtk.Window, event: Gdk.EventKey) -> bool:
        key = event.keyval
        if key in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
            shortcuts = (
                Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.MOD1_MASK | Gdk.ModifierType.SUPER_MASK
            )
            if event.state & shortcuts:
                return False
            win.set_focus_visible(True)
            (self.rows if win.get_focus() == self.close else self.close).grab_focus()
            return True
        if row := self.rows.get_selected_row():
            index = selection_index(key, row.get_index(), len(self.ticks), self.page_size)
            if index is not None:
                self.rows.grab_focus()
                self.rows.select(index)
                return True
            if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_space):
                if win.get_focus() == self.close:
                    self.dismiss()
                else:
                    self.choose(row.get_index())
                return True
        return super().key(win, event)
