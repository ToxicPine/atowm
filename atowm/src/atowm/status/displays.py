"""Match Sway outputs to physical backlights without assuming a primary GPU."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from atowm.session import sway
from atowm.status.device import Level
from atowm.status.process import run

DRM = Path("/sys/class/drm")
BACKLIGHT = Path("/sys/class/backlight")


@dataclass(frozen=True)
class Display:
    output: str
    name: str
    detail: str
    connector: Path | None = None
    edid: bytes = b""
    backlight: str = ""
    bus: str = ""


def connected(path: Path) -> bool:
    return (path / "status").read_text().strip() == "connected"


def internal(path: Path) -> bool:
    return path.name.partition("-")[2].startswith(("eDP-", "LVDS-", "DSI-"))


def backlight(connector: Path) -> str:
    # A native panel driver normally registers the backlight under its connector.
    # Some register under the GPU instead. Require exactly one panel in that case.
    providers = list(BACKLIGHT.glob("*"))
    direct = [p for p in providers if connector.resolve() in p.resolve().parents]
    if direct:
        return direct[0].name if len(direct) == 1 else ""
    card = DRM / connector.name.partition("-")[0]
    gpu = (card / "device").resolve()
    panels = [p for p in DRM.glob(f"{card.name}-*") if internal(p) and connected(p)]
    matches = [p for p in providers if gpu in p.resolve().parents]
    if len(panels) == len(matches) == 1:
        return matches[0].name
    # Platform drivers can live outside the GPU tree. Never guess between panels.
    if len(providers) == 1 and "platform" in providers[0].resolve().parts:
        if sum(internal(p) and connected(p) for p in DRM.glob("card[0-9]*-*")) == 1:
            return providers[0].name
    return ""


def ddc_bus(connector: Path) -> str:
    link = connector / "ddc"
    adapters = [link.resolve()] if link.exists() else list(connector.glob("i2c-*"))
    if len(adapters) == 1 and (match := re.fullmatch(r"i2c-(\d+)", adapters[0].name)):
        return match[1]
    return ""


def serials(edid: bytes) -> set[str]:
    # DRM may expose the descriptor string or the base block's numeric serial.
    number = int.from_bytes(edid[12:16], "little")
    # Sway uses libdisplay-info's padded hexadecimal form for numeric serials.
    result = {str(number), f"0x{number:08X}"} if number else set()
    for offset in range(54, 126, 18):
        if edid[offset : offset + 5] == b"\0\0\0\xff\0":
            result.add(edid[offset + 5 : offset + 18].decode("ascii", "replace").strip())
    return result - {"0", ""}


def match_output(output: str, serial: str) -> tuple[Path, bytes] | None:
    candidates = {}
    for path in DRM.glob("card[0-9]*-*"):
        if path.name.partition("-")[2] != output or not connected(path):
            continue
        edid = (path / "edid").read_bytes()
        identifiers = serials(edid)
        if serial and serial != "Unknown" and identifiers and serial not in identifiers:
            continue
        candidates[path] = edid
    if len(candidates) == 1:
        return next(iter(candidates.items()))
    return None


@dataclass(frozen=True)
class Output:
    display: Display
    origin: tuple[int, int]
    powered: bool = True
    issue: str = ""


def identify(output: str, name: str, serial: str) -> Display:
    match = match_output(output, serial)
    if not match:
        return Display(output, name, output)
    path, edid = match
    if internal(path):
        return Display(output, "Built-in", "Laptop panel", path, edid, backlight=backlight(path))
    return Display(output, name, output, path, edid, bus=ddc_bus(path) if edid else "")


def discover() -> tuple[Output, ...]:
    result: list[Output] = []
    for item in sway.query("get_outputs"):
        if not item.get("active"):
            continue
        output = item["name"]
        rect = item["rect"]
        origin = (rect["x"], rect["y"])
        powered = item.get("power", True)
        name = item.get("model")
        if not name or name == "Unknown":
            name = output
        try:
            display = identify(output, name, item.get("serial") or "")
        except OSError as error:
            # The compositor still sees this output. A bad connector must
            # neither imply removal nor disable the other monitors.
            issue = f"Cannot read {output}: {error.strerror or error}"
            result.append(Output(Display(output, name, output), origin, powered, issue))
        else:
            result.append(Output(display, origin, powered))
    return tuple(result)


def set_backlight(device: str, percent: int) -> Level:
    args = ("brightnessctl", "--class=backlight", f"--device={device}", "--machine-readable")
    run(*args, "set", f"{max(1, min(100, percent))}%")
    _, _, _, value, maximum = run(*args, "info").split(",")
    level = Level(int(value.removesuffix("%")), maximum=max(1, int(maximum)))
    # A panel may have far fewer than 100 backlight steps.
    if abs(level.percent - percent) > max(1, 100 / level.maximum):
        raise ValueError(f"The backlight reported {level.percent}% after requesting {percent}%.")
    return level


def brightness(display: Display, percent: int | None = None, *, maximum: int | None = None) -> Level:
    path = display.connector
    if not path or not connected(path) or (path / "edid").read_bytes() != display.edid:
        raise ValueError("Cannot identify display")
    if display.backlight and backlight(path) == display.backlight:
        if percent is not None:
            return set_backlight(display.backlight, percent)
        # Passive sampling needs neither a process nor write privileges.
        device = BACKLIGHT / display.backlight
        maximum = int((device / "max_brightness").read_text())
        current = int((device / "brightness").read_text())
        if maximum <= 0 or not 0 <= current <= maximum:
            raise ValueError("Invalid backlight level")
        return Level(round(current * 100 / maximum), maximum=maximum)
    if not display.bus or ddc_bus(path) != display.bus:
        raise ValueError("No brightness control")
    device = Path(f"/dev/i2c-{display.bus}")
    if device.exists() and not os.access(device, os.R_OK | os.W_OK):
        raise PermissionError("Permission needed")
    args = ("ddcutil", "--bus", display.bus, "--terse")

    def read() -> tuple[int, int]:
        result = run(*args, "getvcp", "10")
        match = re.search(r"^VCP 10 C (\d+) ([1-9]\d*)$", result, re.MULTILINE)
        if not match:
            raise ValueError("Unrecognized brightness response")
        return int(match[1]), int(match[2])

    if percent is None:
        current, maximum = read()
    else:
        # Reuse the range already probed for this connector and EDID.
        if maximum is None:
            _, maximum = read()
        level = max(1, min(maximum, round(percent * maximum / 100)))
        if ddc_bus(path) != display.bus or (path / "edid").read_bytes() != display.edid:
            raise ValueError("Display changed")
        # Our own read both verifies the change and refreshes the UI.
        run(*args, "--noverify", "setvcp", "10", str(level))
        current, maximum = read()
        if abs(current - level) > 1:
            raise ValueError("The monitor did not confirm the brightness change.")
    return Level(round(current * 100 / maximum), maximum=maximum)
