"""Bounded, synchronous system controls. Called on the shell's worker pool."""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass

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
    bus_call(service, path, PROPERTIES, "Set", args, "()")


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


def default_sink(select: Sink | None = None) -> int:
    if select:
        run("wpctl", "set-default", str(select.ident))
    description = run("wpctl", "inspect", SINK)
    match = re.match(r"id (\d+),", description)
    if not match or (select and int(match[1]) != select.ident):
        raise ValueError("Could not confirm the default output")
    return int(match[1])


def volume(target: Sink, percent: int | None = None, *, muted: bool | None = None) -> Level:
    ident = str(target.ident)
    if percent is not None:
        run("wpctl", "set-volume", ident, f"{max(0, min(100, percent))}%")
    if muted is not None:
        run("wpctl", "set-mute", ident, str(int(muted)))
    result = run("wpctl", "get-volume", ident)
    _, number, *flags = result.split()
    return Level(round(float(number) * 100), "[MUTED]" in flags)


def brightness(device: str, percent: int | None = None) -> Level:
    args = ("brightnessctl", "--class=backlight", f"--device={device}", "--machine-readable")
    if percent is not None:
        run(*args, "set", f"{max(1, min(100, percent))}%")
    _, _, _, value, _ = run(*args, "info").split(",")
    return Level(int(value.removesuffix("%")))
