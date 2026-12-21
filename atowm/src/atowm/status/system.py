"""Bounded, synchronous system controls. Called on the shell's worker pool."""

from __future__ import annotations

import os
import re
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass

from atowm.status import network
from atowm.status.capture import Sink
from atowm.status.dbus import PROPERTIES
from atowm.status.dbus import call as bus_call
from atowm.status.network import NM
from atowm.ui.bindings import GLib

SINK = "@DEFAULT_AUDIO_SINK@"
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


def run(*args: str) -> str:
    return subprocess.run(
        args, capture_output=True, text=True, check=True, timeout=2, env={**os.environ, "LC_ALL": "C"}
    ).stdout.strip()


@dataclass(frozen=True)
class Level:
    percent: int
    muted: bool = False
    maximum: int = 100


def default_sink() -> int:
    description = run("wpctl", "inspect", SINK)
    match = re.match(r"id (\d+),", description)
    if not match:
        raise ValueError("Could not identify the default output.")
    return int(match[1])


def select_sink(target: Sink) -> int:
    run("wpctl", "set-default", str(target.ident))
    # WirePlumber applies routing policy asynchronously. Retry only the read.
    for attempt in range(6):
        if attempt:
            time.sleep(0.1)
        try:
            if default_sink() == target.ident:
                return target.ident
        except subprocess.CalledProcessError:
            # There may briefly be no default while outputs switch.
            continue
    raise ValueError("Could not confirm the default output.")


def volume(target: Sink, percent: int | None = None, *, muted: bool | None = None) -> Level:
    ident = str(target.ident)
    if percent is not None:
        run("wpctl", "set-volume", ident, f"{max(0, min(100, percent))}%")
    if muted is not None:
        run("wpctl", "set-mute", ident, str(int(muted)))
    result = run("wpctl", "get-volume", ident)
    _, number, *flags = result.split()
    level = Level(round(float(number) * 100), "[MUTED]" in flags)
    if muted is not None and level.muted != muted:
        raise ValueError("The output did not confirm the mute change.")
    if percent is not None and abs(level.percent - percent) > 1:
        raise ValueError(f"The output reported {level.percent}% after requesting {percent}%.")
    return level


def brightness(device: str, percent: int | None = None) -> Level:
    args = ("brightnessctl", "--class=backlight", f"--device={device}", "--machine-readable")
    if percent is not None:
        run(*args, "set", f"{max(1, min(100, percent))}%")
    _, _, _, value, maximum = run(*args, "info").split(",")
    level = Level(int(value.removesuffix("%")), maximum=max(1, int(maximum)))
    # A panel may have far fewer than 100 backlight steps.
    if percent is not None and abs(level.percent - percent) > max(1, 100 / level.maximum):
        raise ValueError(f"The backlight reported {level.percent}% after requesting {percent}%.")
    return level
