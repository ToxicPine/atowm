"""Wi-Fi, mobile data and Bluetooth switches, over the services that own them."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from atowm.reading import Unavailable
from atowm.status import network
from atowm.status.dbus import PROPERTIES
from atowm.status.dbus import call as bus_call
from atowm.status.device import Device, Report
from atowm.status.network import NM
from atowm.ui.bindings import GLib

BLUEZ = "org.bluez"
ADAPTER = "org.bluez.Adapter1"
NM_PATH = "/org/freedesktop/NetworkManager"


def set_flag(service: str, path: str, interface: str, name: str, value: bool) -> None:
    args = GLib.Variant("(ssv)", (interface, name, GLib.Variant("b", value)))
    bus_call(service, path, PROPERTIES, "Set", args, "()", timeout_ms=5000)


@dataclass(frozen=True)
class RadioState:
    enabled: bool | None  # None means present but blocked, with a reason below.
    detail: str = ""


type RadioOperation = Callable[[bool | None], RadioState | None]


@dataclass(frozen=True)
class NetworkDevices:
    properties: dict[str, bool]
    types: dict[str, int]


def network_devices() -> NetworkDevices:
    # RadioFlags alone also reports rfkill switches on machines with no modem.
    args = GLib.Variant("(s)", (NM,))
    (props,) = bus_call(NM, NM_PATH, PROPERTIES, "GetAll", args, "(a{sv})").unpack()
    args = GLib.Variant("(ss)", (NM + ".Device", "DeviceType"))
    types = {
        path: bus_call(NM, path, PROPERTIES, "Get", args, "(v)").unpack()[0] for path in props["Devices"]
    }
    return NetworkDevices({k: v for k, v in props.items() if isinstance(v, bool)}, types)


def radio(
    kind: str,
    device_type: int,
    enabled: bool | None,
    detail: Callable[[list[str]], str],
    inventory: NetworkDevices | None,
) -> RadioState | None:
    key = kind + "Enabled"
    if enabled is not None:
        set_flag(NM, NM_PATH, NM, key, enabled)
        inventory = None  # A write always requires a new read-back.
    current = inventory or network_devices()
    props = current.properties
    devices = [path for path, value in current.types.items() if value == device_type]
    if not devices:
        return None
    if not props["NetworkingEnabled"]:
        return RadioState(None, "Networking disabled")
    if not props[kind + "HardwareEnabled"]:
        return RadioState(None, "Hardware blocked")
    if not props[key]:
        return RadioState(False)
    # Metadata is optional. A failed lookup must not hide a working switch.
    try:
        return RadioState(True, detail(devices))
    except (GLib.Error, KeyError):
        return RadioState(True, "Connection unknown")


def wireless(
    enabled: bool | None = None, *, inventory: NetworkDevices | None = None
) -> RadioState | None:
    return radio("Wireless", 2, enabled, network.wifi_detail, inventory)  # NM_DEVICE_TYPE_WIFI


def mobile(enabled: bool | None = None, *, inventory: NetworkDevices | None = None) -> RadioState | None:
    return radio(
        "Wwan", 8, enabled, lambda _: network.mobile_detail(), inventory
    )  # NM_DEVICE_TYPE_MODEM


def bluetooth(enabled: bool | None = None) -> RadioState | None:
    (objects,) = bus_call(
        BLUEZ, "/", "org.freedesktop.DBus.ObjectManager", "GetManagedObjects", None, "(a{oa{sa{sv}}})"
    ).unpack()
    for path in sorted(objects):
        if ADAPTER not in objects[path]:
            continue
        if objects[path][ADAPTER].get("PowerState") == "off-blocked":
            return RadioState(None, "Hardware blocked")
        powered = objects[path][ADAPTER]["Powered"]
        if enabled is not None:
            set_flag(BLUEZ, path, ADAPTER, "Powered", enabled)
            args = GLib.Variant("(ss)", (ADAPTER, "Powered"))
            powered = bus_call(BLUEZ, path, PROPERTIES, "Get", args, "(v)").unpack()[0]
            # The device list predates the power change.
            return RadioState(powered)
        if not powered:
            return RadioState(False)
        connected = [
            device
            for interfaces in objects.values()
            if (device := interfaces.get("org.bluez.Device1"))
            and device.get("Adapter") == path
            and device.get("Connected")
        ]
        if len(connected) == 1:
            device = connected[0]
            name = device.get("Alias") or device.get("Name") or ""
            if not name or name.replace("-", ":").lower() == device.get("Address", "").lower():
                name = "1 device"
            return RadioState(True, name)
        return RadioState(True, f"{len(connected)} devices" if connected else "")
    return None


class Radio(Device[RadioState]):
    def __init__(
        self, pool: ThreadPoolExecutor, report: Report, name: str, operation: RadioOperation
    ) -> None:
        self.operation = operation
        super().__init__(
            pool, report, name, lambda: operation(None), absent="No adapter", confirmation_timeout=5
        )

    def toggle(self, on: bool) -> None:
        if isinstance(self.current, Unavailable) or self.current.value.enabled is None:
            return
        self.submit(lambda: self.operation(on), RadioState(on, self.current.value.detail))

    def confirmed_write(self, value: RadioState) -> bool:
        if value.enabled is None:
            raise ValueError(value.detail)
        return not isinstance(self.current, Unavailable) and value.enabled == self.current.value.enabled
