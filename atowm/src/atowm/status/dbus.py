"""Bounded worker calls and owner-scoped signal subscriptions on GTK."""

from collections.abc import Callable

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


class Watch:
    """Subscribe on GTK's context for exactly one lifetime of a well-known name."""

    def __init__(
        self,
        service: str,
        changed: Callable[[], None],
        signal: Callable[[str, str, GLib.Variant], None],
        bus: Gio.BusType = Gio.BusType.SYSTEM,
        *,
        path: str | None = None,
        properties: tuple[str, ...] = (),
        events: tuple[tuple[str, str], ...] = (),
    ) -> None:
        self.changed, self.signal = changed, signal
        self.connection: Gio.DBusConnection | None = None
        self.owner = ""
        self.subscriptions: list[int] = []
        self.path, self.properties, self.events = path, properties, events
        self.watch = Gio.bus_watch_name(
            bus, service, Gio.BusNameWatcherFlags.NONE, self.appeared, self.vanished
        )

    def appeared(self, bus: Gio.DBusConnection, name: str, owner: str) -> None:
        self.detach()
        self.connection, self.owner = bus, owner
        # Match arg0 on the bus. AP strength and unrelated object trees
        # shouldn't even reach Python when NetworkManager scans.
        for interface in self.properties:
            self.subscriptions.append(
                bus.signal_subscribe(
                    owner,
                    PROPERTIES,
                    "PropertiesChanged",
                    self.path,
                    interface,
                    Gio.DBusSignalFlags.NONE,
                    self.receive,
                )
            )
        for interface, member in self.events:
            self.subscriptions.append(
                bus.signal_subscribe(
                    owner, interface, member, None, None, Gio.DBusSignalFlags.NONE, self.receive
                )
            )
        self.changed()

    def receive(
        self,
        bus: Gio.DBusConnection,
        sender: str | None,
        path: str,
        interface: str,
        member: str,
        args: GLib.Variant,
    ) -> None:
        if bus == self.connection and sender == self.owner:
            self.signal(interface, member, args)

    def detach(self) -> None:
        if self.connection:
            for subscription in self.subscriptions:
                self.connection.signal_unsubscribe(subscription)
            self.subscriptions.clear()
            self.connection = None
            self.owner = ""

    def vanished(self, *_: object) -> None:
        self.detach()
        self.changed()

    def stop(self) -> None:
        Gio.bus_unwatch_name(self.watch)
        self.detach()
