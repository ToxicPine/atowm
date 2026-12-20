"""Read the active link without scanning for nearby networks or starting services."""

from __future__ import annotations

import os
import re
import socket
import subprocess
from dataclasses import dataclass
from ipaddress import ip_address
from pathlib import Path
from typing import TypedDict

import netifaces

from atowm.ui.bindings import Gio, GLib

NM = "org.freedesktop.NetworkManager"
MM = "org.freedesktop.ModemManager1"
PROPERTIES = "org.freedesktop.DBus.Properties"


@dataclass(frozen=True)
class Link:
    label: str
    strength: int | None = None

    @property
    def bars(self) -> int:
        return (self.strength + 24) // 25 if self.strength is not None else 0


def local_interface() -> tuple[str, str] | None:
    """Prefer a default-route interface, then a LAN without a gateway."""
    try:
        defaults = netifaces.gateways().get("default", {})
        interfaces = netifaces.interfaces()
    except OSError:
        return None
    candidates = []
    for name in interfaces:
        try:
            addresses = netifaces.ifaddresses(name)
        except (OSError, ValueError):  # An interface can disappear mid-refresh.
            continue
        for family in (socket.AF_INET, socket.AF_INET6):
            for entry in addresses.get(family, ()):
                if "addr" not in entry:
                    continue
                address = ip_address(entry["addr"].split("%")[0])
                if address.is_loopback or address.is_link_local or address.is_unspecified:
                    continue
                gateway = defaults.get(family)
                primary = gateway is not None and gateway[1] == name
                candidates.append((not primary, address.version, str(address), name))
    return min(candidates)[2:] if candidates else None


def read(
    service: str,
    path: str,
    interface: str,
    method: str,
    args: GLib.Variant | None,
    reply: str,
    *,
    timeout_ms: int = 600,
) -> GLib.Variant:
    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
    return bus.call_sync(
        service,
        path,
        interface,
        method,
        args,
        GLib.VariantType.new(reply),
        Gio.DBusCallFlags.NO_AUTO_START,
        timeout_ms,
    )


def ssid_name(raw: bytes) -> str:
    return (
        "".join(c if c.isprintable() else "�" for c in raw.strip(b"\x00").decode(errors="replace"))
        or "Wi-Fi"
    )


def active_wifi(device: str, *, hidden_name: str = "Wi-Fi") -> Link | None:
    (ap,) = read(
        NM,
        device,
        PROPERTIES,
        "Get",
        GLib.Variant("(ss)", (NM + ".Device.Wireless", "ActiveAccessPoint")),
        "(v)",
    ).unpack()
    if ap == "/":
        return None
    (props,) = read(
        NM,
        ap,
        PROPERTIES,
        "GetAll",
        GLib.Variant("(s)", (NM + ".AccessPoint",)),
        "(a{sv})",
    ).unpack()
    raw = bytes(props.get("Ssid", []))
    return Link(ssid_name(raw) if raw.strip(b"\x00") else hidden_name, props.get("Strength"))


def wifi_detail(devices: list[str]) -> str:
    # NetworkManager can populate ActiveAccessPoint before authentication finishes.
    args = GLib.Variant("(ss)", (NM + ".Device", "State"))
    for device in devices:
        (state,) = read(NM, device, PROPERTIES, "Get", args, "(v)").unpack()
        if state == 100:  # NM_DEVICE_STATE_ACTIVATED
            if link := active_wifi(device, hidden_name="Connected"):
                return link.label
    return "Not connected"


def wifi(name: str) -> Link:
    try:
        (device,) = read(
            NM,
            "/org/freedesktop/NetworkManager",
            NM,
            "GetDeviceByIpIface",
            GLib.Variant("(s)", (name,)),
            "(o)",
        ).unpack()
        if link := active_wifi(device):
            return link
    except GLib.Error:
        pass
    # iwd and wpa_supplicant can manage the link without NetworkManager.
    try:
        output = subprocess.check_output(
            ["iw", "dev", name, "link"],
            stderr=subprocess.DEVNULL,
            timeout=1,
            env={**os.environ, "LC_ALL": "C"},
        )
    except (OSError, subprocess.SubprocessError):
        return Link("Wi-Fi")
    ssid = re.search(rb"^\s*SSID: ([^\n]*)", output, re.MULTILINE)
    signal = re.search(rb"^\s*signal:\s*(-?\d+) dBm", output, re.MULTILINE)
    # Approximate quality between -100 dBm (unusable) and -50 dBm (excellent).
    quality = max(0, min(100, 2 * (int(signal[1]) + 100))) if signal else None
    # iw escapes non-ASCII octets, including bytes in UTF-8 network names.
    raw = re.sub(rb"\\x([0-9A-Fa-f]{2})", lambda m: bytes([int(m[1], 16)]), ssid[1]) if ssid else b""
    return Link(ssid_name(raw), quality)


class ModemProperties(TypedDict, total=False):
    OperatorName: str
    State: int
    Ports: list[tuple[str, int]]
    Bearers: list[str]
    Interface: str
    AccessTechnologies: int
    SignalQuality: tuple[int, bool]


def generation(flags: int) -> str:
    # MMModemAccessTechnology is a bitmask. Non-standalone 5G may also report LTE.
    if flags & (1 << 15):
        return "5G"
    if flags & ((1 << 14) | (1 << 16) | (1 << 17)):
        return "4G"
    if flags & 0x3FE0:  # UMTS through EVDO
        return "3G"
    if flags & 0x1E:  # GSM through EDGE
        return "2G"
    return "Cellular"


def modem_objects() -> dict[str, dict[str, ModemProperties]]:
    return read(
        MM,
        "/org/freedesktop/ModemManager1",
        "org.freedesktop.DBus.ObjectManager",
        "GetManagedObjects",
        None,
        "(a{oa{sa{sv}}})",
    ).unpack()[0]


def mobile_detail() -> str:
    objects = modem_objects()
    for interfaces in objects.values():
        modem = interfaces.get(MM + ".Modem")
        if not modem or modem.get("State") != 11:  # MM_MODEM_STATE_CONNECTED
            continue
        carrier = interfaces.get(MM + ".Modem.Modem3gpp", {}).get("OperatorName", "").strip()
        technology = generation(modem.get("AccessTechnologies", 0))
        if technology == "Cellular":
            return carrier or "Connected"
        return f"{carrier} · {technology}" if carrier else technology
    return "Not connected" if any(MM + ".Modem" in obj for obj in objects.values()) else ""


def cellular(name: str) -> Link | None:
    try:
        objects = modem_objects()
    except GLib.Error:
        return None
    for interfaces in objects.values():
        if not (modem := interfaces.get(MM + ".Modem")):
            continue
        ports = {port for port, _ in modem.get("Ports", [])}
        for path in modem.get("Bearers", []):
            if bearer := objects.get(path, {}).get(MM + ".Bearer"):
                ports.add(bearer.get("Interface", ""))
        if name in ports:
            strength, recent = modem.get("SignalQuality", (0, False))
            return Link(generation(modem.get("AccessTechnologies", 0)), strength if recent else None)
    return None


def connection() -> tuple[Link, str, str]:
    address, name = local_interface() or ("", "")
    device = Path("/sys/class/net") / name
    if not name:
        link = Link("Offline")
    elif name.startswith("wl") or (device / "phy80211").exists() or (device / "wireless").exists():
        link = wifi(name)
    elif name.startswith(("en", "eth")):
        link = Link("Ethernet")
    elif modem := cellular(name):
        link = modem
    elif name.startswith(("ww", "rmnet", "ppp")):
        link = Link("Cellular")
    else:
        link = Link("Ethernet" if (device / "device").exists() else name)
    return link, name, address
