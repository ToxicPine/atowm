"""Volume, routing and mute state of the default devices, through WirePlumber."""

from __future__ import annotations

import re
import subprocess
import time

from atowm.status.capture import Sink
from atowm.status.device import Level
from atowm.status.process import run

SINK = "@DEFAULT_AUDIO_SINK@"
MIC = "@DEFAULT_AUDIO_SOURCE@"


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


def microphone(enable: bool | None = None) -> bool:
    """Read whether the default input is live, after an optional mute change."""
    if enable is not None:
        run("wpctl", "set-mute", MIC, "0" if enable else "1")
    volume = run("wpctl", "get-volume", MIC)
    if re.fullmatch(r"Volume: [0-9]+(?:\.[0-9]+)?( \[MUTED\])?", volume):
        return not volume.endswith("[MUTED]")
    raise ValueError("Microphone state unknown")
