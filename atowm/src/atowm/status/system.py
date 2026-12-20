"""Bounded, synchronous system controls. Called on the shell's worker pool."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass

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


def wireless(enabled: bool | None = None) -> bool | None:
    if enabled is not None:
        set_flag(NM, NM_PATH, NM, "WirelessEnabled", enabled)
    args = GLib.Variant("(s)", (NM,))
    (props,) = bus_call(NM, NM_PATH, PROPERTIES, "GetAll", args, "(a{sv})").unpack()
    # NM_RADIO_FLAG_WLAN_AVAILABLE. A hardware kill switch takes precedence.
    if not (props["RadioFlags"] & 1 and props["WirelessHardwareEnabled"] and props["NetworkingEnabled"]):
        return None
    return props["WirelessEnabled"]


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


def volume(percent: int | None = None, *, muted: bool | None = None) -> Level:
    if percent is not None:
        run("wpctl", "set-volume", SINK, f"{max(0, min(100, percent))}%")
    if muted is not None:
        run("wpctl", "set-mute", SINK, str(int(muted)))
    result = run("wpctl", "get-volume", SINK)
    _, number, *flags = result.split()
    return Level(round(float(number) * 100), "[MUTED]" in flags)


def brightness(percent: int | None = None) -> Level:
    # Restrict discovery to displays. Never select a keyboard or status LED.
    args = ("brightnessctl", "--class=backlight", "--machine-readable")
    if percent is not None:
        run(*args, "set", f"{max(1, min(100, percent))}%")
    _, _, _, value, _ = run(*args, "info").split(",")
    return Level(int(value.removesuffix("%")))
