"""Asynchronous calls to an object that another application exports."""

from __future__ import annotations

import time
from collections.abc import Callable
from functools import cache
from math import ceil

from atowm.ui.bindings import Gio, GLib

TIMEOUT_MS = 2000
# Applications often send several signals for one change.
BURST_MS = 5
GONE = (
    Gio.DBusError.UNKNOWN_OBJECT,
    Gio.DBusError.UNKNOWN_INTERFACE,
    Gio.DBusError.UNKNOWN_METHOD,
    Gio.DBusError.SERVICE_UNKNOWN,
    Gio.DBusError.NAME_HAS_NO_OWNER,
)


def is_error(error: GLib.Error, *codes: Gio.DBusError) -> bool:
    return any(error.matches(Gio.dbus_error_quark(), code) for code in codes)


variant_type = cache(GLib.VariantType.new)


def lookup(properties: GLib.Variant, key: str, kind: str) -> GLib.Variant | None:
    """Read one entry of an a{sv}. Applications can omit it or send the wrong type."""
    return properties.lookup_value(key, variant_type(kind))


def text(properties: GLib.Variant, key: str, limit: int = 512) -> str:
    value = lookup(properties, key, "s")
    return value.get_string()[:limit] if value else ""


class Refresh:
    """Combine change signals and keep at most one read outstanding.

    An application that answers slowly could otherwise deliver replies out of order.
    """

    def __init__(self, read: Callable[[], None], interval: int) -> None:
        """Read a lone change almost at once, and a stream of them no faster than the interval in ms."""
        self.read, self.interval = read, interval
        self.timer = 0
        self.started = 0.0
        self.busy = self.stale = False

    def request(self, delay: int = 0) -> None:
        if self.busy:
            self.stale = True
        elif not self.timer:
            wait = self.interval - (time.monotonic() - self.started) * 1000
            self.timer = GLib.timeout_add(max(delay, BURST_MS, ceil(wait)), self.start)

    def start(self) -> bool:
        self.timer = 0
        self.busy = True
        self.started = time.monotonic()
        self.read()
        return GLib.SOURCE_REMOVE

    def finish(self) -> None:
        """Call this for every reply, including errors."""
        self.busy = False
        if self.stale:
            self.stale = False
            self.request()

    def stop(self) -> None:
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        self.busy = self.stale = False


class Peer:
    def __init__(self, bus: Gio.DBusConnection, owner: str, path: str, interface: str) -> None:
        self.bus, self.owner, self.path, self.interface = bus, owner, path, interface
        self.pending = Gio.Cancellable()

    def call(
        self,
        method: str,
        args: GLib.Variant | None = None,
        reply: str = "()",
        done: Callable[[GLib.Variant], object] | None = None,
        failed: Callable[[GLib.Error], object] | None = None,
        *,
        interface: str = "",
    ) -> None:
        """Report the result on the GTK thread, unless the caller stops first."""

        def finish(bus: Gio.DBusConnection, result: Gio.AsyncResult) -> None:
            try:
                value = bus.call_finish(result)
            except GLib.Error as error:
                if failed and not self.pending.is_cancelled():
                    failed(error)
                return
            if done and not self.pending.is_cancelled():
                done(value)

        self.bus.call(
            self.owner,
            self.path,
            interface or self.interface,
            method,
            args,
            variant_type(reply),
            Gio.DBusCallFlags.NO_AUTO_START,
            TIMEOUT_MS,
            # Always deliver calls that expect no result, such as a click before the menu closes.
            self.pending if done or failed else None,
            finish,
        )

    def subscribe(self, received: Callable[..., None]) -> int:
        return self.bus.signal_subscribe(
            self.owner, self.interface, None, self.path, None, Gio.DBusSignalFlags.NONE, received
        )

    def stop(self) -> None:
        self.pending.cancel()
