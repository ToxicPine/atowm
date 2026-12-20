"""Bounded, synchronous system controls. Called on the shell's worker pool."""

from __future__ import annotations

import os
import re
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from threading import Event

from atowm.status.capture import Sink
from atowm.status.network import NM, PROPERTIES
from atowm.status.network import read as bus_call
from atowm.ui.bindings import GLib

SINK = "@DEFAULT_AUDIO_SINK@"
BLUEZ = "org.bluez"
ADAPTER = "org.bluez.Adapter1"
NM_PATH = "/org/freedesktop/NetworkManager"


def set_flag(service: str, path: str, interface: str, name: str, value: bool) -> None:
    args = GLib.Variant("(ssv)", (interface, name, GLib.Variant("b", value)))
    bus_call(service, path, PROPERTIES, "Set", args, "()", timeout_ms=5000)


def change_radio(
    operation: Callable[[bool | None], bool | None], enabled: bool, superseded: Event
) -> bool | None:
    """Some adapters acknowledge the request before their state changes."""
    deadline = time.monotonic() + 5
    state = operation(enabled)
    while state != enabled:
        if state is None:
            raise ValueError("Adapter unavailable")
        if time.monotonic() >= deadline:
            raise ValueError("The device did not confirm the change.")
        if superseded.wait(0.25):
            break
        state = operation(None)
    return state


def radio(kind: str, device_type: int, enabled: bool | None) -> bool | None:
    # RadioFlags alone also reports rfkill switches on machines with no modem.
    key = kind + "Enabled"
    if enabled is not None:
        set_flag(NM, NM_PATH, NM, key, enabled)
    args = GLib.Variant("(s)", (NM,))
    (props,) = bus_call(NM, NM_PATH, PROPERTIES, "GetAll", args, "(a{sv})").unpack()
    if not props[kind + "HardwareEnabled"] or not props["NetworkingEnabled"]:
        return None
    args = GLib.Variant("(ss)", (NM + ".Device", "DeviceType"))
    for path in props["Devices"]:
        if bus_call(NM, path, PROPERTIES, "Get", args, "(v)").unpack()[0] == device_type:
            return props[key]
    return None


def wireless(enabled: bool | None = None) -> bool | None:
    return radio("Wireless", 2, enabled)  # NM_DEVICE_TYPE_WIFI


def mobile(enabled: bool | None = None) -> bool | None:
    return radio("Wwan", 8, enabled)  # NM_DEVICE_TYPE_MODEM


def bluetooth(enabled: bool | None = None) -> bool | None:
    (objects,) = bus_call(
        BLUEZ, "/", "org.freedesktop.DBus.ObjectManager", "GetManagedObjects", None, "(a{oa{sa{sv}}})"
    ).unpack()
    for path in sorted(objects):
        if ADAPTER in objects[path]:
            if enabled is None:
                return objects[path][ADAPTER]["Powered"]
            set_flag(BLUEZ, path, ADAPTER, "Powered", enabled)
            args = GLib.Variant("(ss)", (ADAPTER, "Powered"))
            return bus_call(BLUEZ, path, PROPERTIES, "Get", args, "(v)").unpack()[0]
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
