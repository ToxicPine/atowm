"""Battery, network, sound and capture readings from macOS, as one event stream."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Iterable, Iterator
from typing import Literal, TypedDict

from atowm.reading import Absent, Failed, Ready, State
from atowm.status.battery import Battery
from atowm.status.capture import PipeWire, Sink, Snapshot, Source
from atowm.status.device import Level
from atowm.status.network import Connection, Link
from atowm.status.radios import RadioState


class BatteryInfo(TypedDict):
    percent: int
    state: Literal["charging", "discharging", "charged", "waiting"]
    low: bool


class NetworkInfo(TypedDict):
    interface: str
    address: str
    kind: Literal["wifi", "ethernet", "cellular", "other"]
    name: str
    strength: int | None


class WifiInfo(TypedDict):
    enabled: bool
    connected: bool
    name: str


class OutputInfo(TypedDict):
    id: int
    name: str
    detail: str
    percent: int | None
    muted: bool | None


class InputInfo(TypedDict):
    id: int
    muted: bool | None
    running: bool


class Info(TypedDict):
    battery: BatteryInfo | None
    network: NetworkInfo | None
    wifi: WifiInfo | None
    outputs: list[OutputInfo] | None
    output: int
    input: InputInfo | None
    camera: bool


latest: Info | None = None


def info() -> Info:
    if latest is None:
        raise ValueError("macOS status unavailable")
    return latest


def change(*args: str) -> Info:
    """macOS reads the setting back, so its answer already confirms the change."""
    result = subprocess.run(["atowm-mac", "set", *args], capture_output=True, text=True, timeout=5)
    if result.returncode:
        raise ValueError(json.loads(result.stderr)["error"])
    return json.loads(result.stdout)


class Monitor(PipeWire):
    """The same subscription, with macOS in place of PipeWire."""

    command = ("atowm-mac", "watch")

    def parse(self, lines: Iterable[str]) -> Iterator[Snapshot]:
        global latest
        revision = 0
        try:
            for line in lines:
                old, latest = latest, json.loads(line)
                if old and (old["output"], old["input"]) != (latest["output"], latest["input"]):
                    revision += 1
                yield snapshot(latest, self.generation, revision)
        finally:
            latest = None


def snapshot(state: Info, generation: int, revision: int) -> Snapshot:
    source, outputs = state["input"], state["outputs"] or []
    active = {Source.MIC: source is not None and source["running"], Source.CAMERA: state["camera"]}
    return Snapshot(
        frozenset(kind for kind, running in active.items() if running),
        # CoreAudio identifiers are unique until the audio server restarts.
        tuple(Sink(o["id"], o["id"], o["name"], o["detail"], generation) for o in outputs),
        {o["id"]: (o["percent"], o["muted"]) for o in outputs},
        {source["id"]: source["muted"]} if source else {},
        revision,
    )


class BatteryState(State[Battery]):
    def refresh(self) -> None:
        if latest is None:
            self.publish(Failed("macOS status unavailable"))
        elif (found := latest["battery"]) is None:
            self.publish(Absent("No battery"))
        else:
            # UPower's numbering, which the indicator already draws.
            state = {"charging": 1, "discharging": 2, "charged": 4, "waiting": 5}[found["state"]]
            self.publish(Ready(Battery(found["percent"], state, 3 if found["low"] else 1)))

    def stop(self) -> None:
        self.listeners.clear()


def connection() -> Connection:
    if (found := info()["network"]) is None:
        return Link("Offline"), "", ""
    names = {"wifi": found["name"] or "Wi-Fi", "ethernet": "Ethernet", "cellular": "Cellular"}
    link = Link(names.get(found["kind"], found["name"]), found["strength"])
    return link, found["interface"], found["address"]


def wireless(enabled: bool | None = None) -> RadioState | None:
    state = info() if enabled is None else change("wifi", "on" if enabled else "off")
    if (wifi := state["wifi"]) is None:
        return None
    if not wifi["enabled"]:
        return RadioState(False)
    # Location Services can withhold the name of a connected network.
    return RadioState(True, wifi["name"] or ("Connected" if wifi["connected"] else "Not connected"))


def mobile(_: bool | None = None) -> RadioState | None:
    return None


def bluetooth(_: bool | None = None) -> RadioState | None:
    raise ValueError("Managed in System Settings")


def default_sink() -> int:
    return info()["output"]


def select_sink(target: Sink) -> int:
    if change("output", str(target.ident))["output"] != target.ident:
        raise ValueError("Could not confirm the default output.")
    return target.ident


def volume(target: Sink, percent: int | None = None, *, muted: bool | None = None) -> Level:
    state = info()
    if percent is not None:
        state = change("volume", str(target.ident), str(percent))
    if muted is not None:
        state = change("mute", str(target.ident), "on" if muted else "off")
    output = next((o for o in state["outputs"] or [] if o["id"] == target.ident), None)
    if output is None:
        raise ValueError("Output disconnected")
    if output["percent"] is None:
        raise ValueError("No volume control")
    return Level(output["percent"], bool(output["muted"]))


def microphone(enabled: bool | None = None) -> bool | None:
    state = info() if enabled is None else change("microphone", "on" if enabled else "off")
    if (source := state["input"]) is None:
        return None
    if source["muted"] is None:
        raise ValueError("This microphone cannot be muted")
    return not source["muted"]


def camera(_: bool | None = None) -> bool | None:
    raise ValueError("Managed in System Settings")
