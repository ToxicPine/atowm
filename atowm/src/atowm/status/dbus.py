"""Bounded system bus calls for the shell worker pool."""

from atowm.ui.bindings import Gio, GLib

PROPERTIES = "org.freedesktop.DBus.Properties"


def call(
    service: str,
    path: str,
    interface: str,
    method: str,
    args: GLib.Variant | None,
    reply: str,
    *,
    timeout_ms: int = 600,
    activate: bool = False,
) -> GLib.Variant:
    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
    return bus.call_sync(
        service,
        path,
        interface,
        method,
        args,
        GLib.VariantType.new(reply),
        Gio.DBusCallFlags.NONE if activate else Gio.DBusCallFlags.NO_AUTO_START,
        timeout_ms,
    )
