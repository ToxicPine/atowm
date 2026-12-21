"""One UPower display device combines the laptop batteries for all outputs."""

from __future__ import annotations

from dataclasses import dataclass

from atowm.reading import Absent, Failed, Ready, State
from atowm.status.device import error_detail
from atowm.ui import glyphs
from atowm.ui.bindings import Gio, GLib, Gtk
from atowm.ui.widgets import label, set_class

NAME = "org.freedesktop.UPower"
PATH = "/org/freedesktop/UPower/devices/DisplayDevice"
INTERFACE = NAME + ".Device"

# UPower Device.State
STATES = {
    1: "Charging",
    2: "Discharging",
    3: "Empty",
    4: "Fully charged",
    5: "Waiting to charge",
    6: "Waiting to discharge",
}


@dataclass(frozen=True)
class Battery:
    percent: int
    state: int
    warning: int

    @property
    def icon(self) -> str:
        level = self.percent // 10 * 10
        if self.state == 4 or (self.state == 1 and level == 100):
            return "battery-level-100-charged-symbolic"
        if self.state == 1:
            return f"battery-level-{level}-charging-symbolic"
        if self.state == 5:
            return f"battery-level-{level}-plugged-in-symbolic"
        return f"battery-level-{level}-symbolic"

    @property
    def description(self) -> str:
        text = f"Battery · {self.percent}%"
        return f"{text} · {STATES[self.state]}" if self.state in STATES else text


class BatteryMonitor(State[Battery]):
    def __init__(self, bus: Gio.BusType = Gio.BusType.SYSTEM) -> None:
        super().__init__()
        self.device: Gio.DBusProxy | None = None
        self.cancel = Gio.Cancellable()
        Gio.DBusProxy.new_for_bus(
            bus,
            Gio.DBusProxyFlags.GET_INVALIDATED_PROPERTIES,
            None,
            NAME,
            PATH,
            INTERFACE,
            self.cancel,
            self.ready,
        )

    def ready(self, _: object, result: Gio.AsyncResult) -> None:
        try:
            device = Gio.DBusProxy.new_for_bus_finish(result)
        except GLib.Error as error:
            if not self.cancel.is_cancelled():
                self.publish(Failed(error_detail(error)))
            return
        if self.cancel.is_cancelled():
            return
        self.device = device
        self.handlers = (
            device.connect("g-properties-changed", self.update),
            device.connect("notify::g-name-owner", self.update),
        )
        self.update(device)

    def update(self, device: Gio.DBusProxy, *_: object) -> None:
        props = {
            key: value.unpack()
            for key in ("Type", "IsPresent", "Percentage", "State", "WarningLevel")
            if (value := device.get_cached_property(key)) is not None
        }
        # The display device may instead represent a desktop UPS.
        percent = props.get("Percentage")
        if not device.get_name_owner():
            self.publish(Failed("UPower unavailable"))
        elif "Type" not in props or "IsPresent" not in props:
            self.publish(Failed("Incomplete battery information"))
        elif props["Type"] != 2 or not props["IsPresent"]:
            self.publish(Absent("No battery"))
        elif percent is None or not 0 <= percent <= 100:
            self.publish(Failed("Battery percentage unknown"))
        else:
            self.publish(
                Ready(Battery(round(percent), props.get("State", 0), props.get("WarningLevel", 0)))
            )

    def stop(self) -> None:
        self.listeners.clear()
        self.cancel.cancel()
        if self.device:
            for handler in self.handlers:
                self.device.disconnect(handler)
            self.device = None


class BatteryIndicator(Gtk.Button):
    def __init__(self, show_percentage: bool) -> None:
        super().__init__()
        self.set_can_focus(False)
        row = Gtk.Box(spacing=5)
        self.add(row)
        row.show()
        self.get_style_context().add_class("battery")
        self.icon = Gtk.Image()
        self.icon.set_pixel_size(16)
        self.icon.set_size_request(glyphs.STATUS_GRID, glyphs.STATUS_GRID)
        self.percent = label("")
        self.percent.set_xalign(0.5)
        row.add(self.icon)
        row.add(self.percent)
        self.icon.show()
        self.percent.set_visible(show_percentage)
        self.set_no_show_all(True)

    def display(self, battery: Battery | None) -> None:
        if battery is None:
            self.hide()
            return
        self.icon.set_from_icon_name(battery.icon, Gtk.IconSize.MENU)
        self.percent.set_text(f"{battery.percent}%")
        self.set_tooltip_text(f"Change power mode  ·  Super+Shift+B\n{battery.description}")
        self.get_accessible().set_name(f"Change power mode · {battery.description}")
        set_class(self, "low", battery.warning >= 3)
        self.show()
