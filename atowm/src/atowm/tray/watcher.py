"""The session's StatusNotifierWatcher. Applications register their icons here."""

from __future__ import annotations

import logging
import re
import time
from pathlib import Path
from typing import NamedTuple

from atowm.reading import Absent, Failed, Ready, State
from atowm.status.device import Report
from atowm.tray.item import Item, Look
from atowm.ui.bindings import Gio, GLib

NAME = "org.kde.StatusNotifierWatcher"
PATH = "/StatusNotifierWatcher"
ITEM_PATH = "/StatusNotifierItem"
MAX_ITEMS = 64
RAISE_SECONDS = 3
INTERFACE = f"""
<node><interface name="{NAME}">
  <method name="RegisterStatusNotifierItem"><arg type="s"/></method>
  <method name="RegisterStatusNotifierHost"><arg type="s"/></method>
  <property name="RegisteredStatusNotifierItems" type="as" access="read"/>
  <property name="IsStatusNotifierHostRegistered" type="b" access="read"/>
  <property name="ProtocolVersion" type="i" access="read"/>
  <signal name="StatusNotifierItemRegistered"><arg type="s"/></signal>
  <signal name="StatusNotifierItemUnregistered"><arg type="s"/></signal>
  <signal name="StatusNotifierHostRegistered"/>
</interface></node>
"""


class Entry(NamedTuple):
    item: Item
    look: Look


def address(service: str, sender: str) -> tuple[str, str] | None:
    """KDE sends a bus name, Ayatana an object path and Electron both together."""
    name, slash, path = service.partition("/")
    name, path = name or sender, slash + path or ITEM_PATH
    if not Gio.dbus_is_name(name) or not GLib.Variant.is_object_path(path):
        return None
    return name, path


def sandbox(process: int) -> str:
    """The Flatpak instance of a process, or nothing for other applications."""
    try:
        # Flatpak puts the same file in the application's sandbox and its bus proxy's.
        info = Path(f"/proc/{process}/root/.flatpak-info").read_text()
    except (OSError, ValueError):
        return ""
    found = re.search(r"^instance-id=(\S+)$", info, re.MULTILINE)
    return found[1] if found else ""


class Tray(State[tuple[Entry, ...]]):
    def __init__(self, report: Report) -> None:
        super().__init__()
        self.report = report
        self.items: dict[str, Item] = {}
        self.used = (0, 0.0)
        self.connection: Gio.DBusConnection | None = None
        self.registration = 0
        # Queue behind another tray. Applications register again when the name changes owner.
        self.owner = Gio.bus_own_name(
            Gio.BusType.SESSION,
            NAME,
            Gio.BusNameOwnerFlags.NONE,
            self.register,
            self.acquired,
            self.lost,
        )

    def register(self, bus: Gio.DBusConnection, _: str) -> None:
        self.connection = bus
        info = Gio.DBusNodeInfo.new_for_xml(INTERFACE)
        self.registration = bus.register_object(PATH, info.interfaces[0], self.call, self.read, None)

    def acquired(self, _: Gio.DBusConnection, name: str) -> None:
        self.refresh()
        self.emit("StatusNotifierHostRegistered")

    def lost(self, bus: Gio.DBusConnection | None, name: str) -> None:
        for item in tuple(self.items.values()):
            self.remove(item)
        reading = Absent("Another tray is running") if bus else Failed("No session bus")
        logging.warning("%s unavailable. No application icons. %s.", name, reading.message)
        self.publish(reading)

    def emit(self, signal: str, service: str | None = None) -> None:
        if self.connection:
            args = GLib.Variant("(s)", (service,)) if service else None
            self.connection.emit_signal(None, PATH, NAME, signal, args)

    def read(self, _bus: object, _sender: str, _path: str, _interface: str, name: str) -> GLib.Variant:
        if name == "RegisteredStatusNotifierItems":
            return GLib.Variant("as", tuple(self.items))
        if name == "IsStatusNotifierHostRegistered":
            return GLib.Variant("b", True)
        return GLib.Variant("i", 0)

    def call(
        self,
        bus: Gio.DBusConnection,
        sender: str,
        path: str,
        interface: str,
        method: str,
        params: GLib.Variant,
        invocation: Gio.DBusMethodInvocation,
    ) -> None:
        if method == "RegisterStatusNotifierItem":
            target = address(params.unpack()[0], sender)
            if target is None:
                invocation.return_dbus_error(
                    "org.freedesktop.DBus.Error.InvalidArgs", "Invalid status item"
                )
                return
            key = "".join(target)
            if item := self.items.get(key):
                item.redrawn = True
                item.refresh.request()
            elif len(self.items) >= MAX_ITEMS:
                invocation.return_dbus_error(
                    "org.freedesktop.DBus.Error.LimitsExceeded", "Too many status items"
                )
                return
            else:
                self.items[key] = Item(
                    bus,
                    *target,
                    changed=self.refresh,
                    gone=self.remove,
                    report=self.report,
                    used=self.expect,
                )
                self.emit("StatusNotifierItemRegistered", key)
        invocation.return_value(None)

    def refresh(self) -> None:
        self.publish(Ready(tuple(Entry(item, item.look) for item in self.items.values() if item.look)))

    def remove(self, item: Item) -> None:
        key = item.service + item.path
        if self.items.get(key) is item:
            del self.items[key]
            item.stop()
            self.emit("StatusNotifierItemUnregistered", key)
            self.refresh()

    def expect(self, process: int) -> None:
        self.used = process, time.monotonic()

    def raises(self, process: int) -> bool:
        """Whether this process may take focus because the user just used its icon."""
        expected, since = self.used
        if not process or not expected or time.monotonic() - since > RAISE_SECONDS:
            return False
        # A Flatpak application reaches the bus through a separate proxy process.
        if process != expected and (not (instance := sandbox(process)) or instance != sandbox(expected)):
            return False
        self.used = (0, 0.0)
        return True

    def stop(self) -> None:
        self.listeners.clear()
        Gio.bus_unown_name(self.owner)
        for item in self.items.values():
            item.stop()
        self.items.clear()
        if self.connection and self.registration:
            self.connection.unregister_object(self.registration)
        self.connection = None
