"""Choose a system power profile from the battery button."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from atowm.status.dbus import PROPERTIES, call
from atowm.status.device import DeviceQueue
from atowm.status.icons import Icon
from atowm.ui.bindings import Gdk, GLib, Gtk
from atowm.ui.overlay import Overlay, Results
from atowm.ui.picker import PickerRows
from atowm.ui.widgets import PAGE_SIZE, box, clipped_label, selection_index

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


def read_profiles() -> Profiles:
    query = GLib.Variant("(s)", (SERVICE,))
    (props,) = call(
        SERVICE, PATH, PROPERTIES, "GetAll", query, "(a{sv})", timeout_ms=3000, activate=True
    ).unpack()
    active = props.get("ActiveProfile")
    available = tuple(dict.fromkeys(p["Profile"] for p in props.get("Profiles", ()) if p.get("Profile")))
    if active not in available:
        raise ValueError("No available power mode is active.")
    return Profiles(active, available)


class PowerMode(Overlay):
    def __init__(self, ui: Shell, monitor: Gdk.Monitor | None) -> None:
        super().__init__(ui, "Power mode", "atowm-power", 334, ui.clear_prompt, monitor)
        self.scroll = Results(ui.catalogue)
        self.rows = PickerRows(self.scroll)
        self.rows.set_can_focus(True)
        self.rows.set_activate_on_single_click(True)
        self.rows.connect("row-activated", lambda _, row: self.choose(row.get_index()))
        spinner = Gtk.Spinner()
        spinner.set_size_request(-1, 40)
        spinner.start()
        spinner.show()
        self.rows.set_placeholder(spinner)
        fields = box(True, style="fields")
        fields.add(self.scroll)
        self.body.add(fields)
        self.active = ""
        self.missed_read = False
        self.ticks: dict[str, Icon] = {}
        self.page = PAGE_SIZE
        self.device = DeviceQueue(self, "power mode", profiles, self.display)
        self.show(self.rows)
        self.window.set_focus_visible(monitor is None)
        self.device.refresh()
        timer = GLib.timeout_add_seconds(3, self.refresh)
        self.window.connect("destroy", lambda _: GLib.source_remove(timer))

    def refresh(self) -> bool:
        self.device.refresh()
        return GLib.SOURCE_CONTINUE

    def notify_error(self, title: str, detail: str) -> None:
        self.error_id = self.ui.notifications.error(title, detail, self.error_id, transient=True)

    def rebuild(self, modes: tuple[str, ...]) -> None:
        for row in self.rows.get_children():
            row.destroy()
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
            self.ticks[mode] = Icon("check", 18)
            content.add(self.ticks[mode])
            row = Gtk.ListBoxRow()
            row.set_can_focus(False)
            row.add(content)
            self.rows.add(row)
        self.rows.show_all()
        self.page = self.rows.fit(self.rows.height_limit(self.window, self.body), PAGE_SIZE)

    def display(self, state: Profiles | None) -> None:
        if state is None:
            # Let a restarting daemon recover before dismissing an open picker.
            if self.active and not self.missed_read:
                self.missed_read = True
                return
            self.notify_error("Power modes unavailable", "Could not read the system power modes.")
            self.dismiss()
            return
        self.missed_read = False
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
        mode = tuple(self.ticks)[index]
        if mode != self.active:
            self.mark(mode)
            self.device.submit(lambda: profiles(mode))

    def key(self, win: Gtk.Window, event: Gdk.EventKey) -> bool:
        key = event.keyval
        if key in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
            shortcuts = Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.MOD1_MASK | Gdk.ModifierType.SUPER_MASK
            if event.state & shortcuts:
                return False
            win.set_focus_visible(True)
            (self.rows if win.get_focus() == self.close else self.close).grab_focus()
            return True
        if row := self.rows.get_selected_row():
            index = selection_index(key, row.get_index(), len(self.ticks), self.page)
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
