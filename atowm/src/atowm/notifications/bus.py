"""Serve desktop notifications without displacing another session daemon."""

from __future__ import annotations

import sys
from collections.abc import Callable

from atowm.notifications.feed import Notice
from atowm.ui.bindings import Gio, GLib

NAME = "org.freedesktop.Notifications"
PATH = "/org/freedesktop/Notifications"
INTERFACE = f"""
<node><interface name="{NAME}">
  <method name="GetCapabilities"><arg direction="out" type="as"/></method>
  <method name="GetServerInformation">
    <arg direction="out" type="s"/><arg direction="out" type="s"/>
    <arg direction="out" type="s"/><arg direction="out" type="s"/>
  </method>
  <method name="Notify">
    <arg type="s"/><arg type="u"/><arg type="s"/><arg type="s"/>
    <arg type="s"/><arg type="as"/><arg type="a{{sv}}"/><arg type="i"/>
    <arg direction="out" type="u"/>
  </method>
  <method name="CloseNotification"><arg type="u"/></method>
  <signal name="NotificationClosed"><arg type="u"/><arg type="u"/></signal>
  <signal name="ActionInvoked"><arg type="u"/><arg type="s"/></signal>
</interface></node>
"""


class NotificationBus:
    def __init__(self, push: Callable[[Notice, int], int], close: Callable[[int], bool]) -> None:
        self.push, self.close = push, close
        self.connection: Gio.DBusConnection | None = None
        self.registration = 0
        self.owner = Gio.bus_own_name(
            Gio.BusType.SESSION,
            NAME,
            Gio.BusNameOwnerFlags.DO_NOT_QUEUE,
            self.register,
            self.acquired,
            self.lost,
        )

    def register(self, bus: Gio.DBusConnection, _: str) -> None:
        info = Gio.DBusNodeInfo.new_for_xml(INTERFACE)
        self.registration = bus.register_object(PATH, info.interfaces[0], self.call)
        self.connection = bus

    def acquired(self, bus: Gio.DBusConnection, _: str) -> None:
        self.connection = bus

    def lost(self, _: Gio.DBusConnection | None, name: str) -> None:
        self.unregister()
        print(f"atowm: {name} unavailable. Only workspace notifications are active.", file=sys.stderr)

    def unregister(self) -> None:
        if self.connection and self.registration:
            self.connection.unregister_object(self.registration)
        self.registration = 0
        self.connection = None

    def stop(self) -> None:
        Gio.bus_unown_name(self.owner)
        self.unregister()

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
        if method == "GetCapabilities":
            result = GLib.Variant("(as)", (["body", "actions", "persistence"],))
        elif method == "GetServerInformation":
            result = GLib.Variant("(ssss)", ("atowm", "atowm", "0.1.0", "1.2"))
        elif method == "CloseNotification":
            if not self.close(params.unpack()[0]):
                invocation.return_dbus_error(NAME + ".InvalidId", "Unknown notification")
                return
            result = GLib.Variant("()", ())
        else:
            app, replace, _, summary, text, actions, hints, timeout = params.unpack()
            item = Notice(
                app[:128] or "Application",
                summary[:512],
                text[:16384],
                actions=tuple(zip(actions[::2], actions[1::2], strict=False)),
                urgent=hints.get("urgency") == 2,
                resident=bool(hints.get("resident")),
                transient=bool(hints.get("transient")),
                timeout_ms=timeout,
            )
            result = GLib.Variant("(u)", (self.push(item, replace),))
        invocation.return_value(result)

    def closed(self, ident: int, reason: int) -> None:
        if self.connection:
            self.connection.emit_signal(
                None, PATH, NAME, "NotificationClosed", GLib.Variant("(uu)", (ident, reason))
            )

    def invoke(self, ident: int, key: str) -> None:
        if self.connection:
            self.connection.emit_signal(
                None, PATH, NAME, "ActionInvoked", GLib.Variant("(us)", (ident, key))
            )
