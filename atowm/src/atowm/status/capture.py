"""Share one PipeWire event stream for capture indicators and audio outputs."""

from __future__ import annotations

import json
import os
import subprocess
import threading
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from enum import StrEnum
from typing import TypedDict

from atowm.reading import Failed, Reading, Ready, Unavailable

# As the kernel reports them, including the newline.
RECORDERS = (b"wf-recorder\n", b"wl-screenrec\n")


class Source(StrEnum):
    SCREEN = "Screen capture"
    MIC = "Microphone"
    CAMERA = "Camera"


def capture_activity(
    pipewire: Reading[frozenset[Source]], recorder: Reading[bool], extra: set[Source]
) -> dict[Source, Reading[bool]]:
    """Any positive report wins. Only report inactivity when all relevant checks succeeded."""

    def activity(source: Source) -> Reading[bool]:
        if source in extra or (not isinstance(pipewire, Unavailable) and source in pipewire.value):
            return Ready(True)
        if source == Source.SCREEN:
            if isinstance(recorder, Ready) and recorder.value:
                return Ready(True)
            if isinstance(recorder, Failed):
                return recorder
            if isinstance(recorder, Unavailable) and not isinstance(pipewire, Failed):
                return recorder
        if isinstance(pipewire, Unavailable):
            return pipewire
        return Ready(False)

    return {source: activity(source) for source in Source}


class Info(TypedDict, total=False):
    params: dict[str, list[dict[str, object]]]
    state: str
    props: dict[str, object]


class Change(TypedDict, total=False):
    id: int
    type: str
    info: Info | None
    props: dict[str, object]


def source(info: Info) -> Source | None:
    if info.get("state") != "running":
        return None
    props = info.get("props", {})
    kind = str(props.get("media.class", ""))
    if kind in ("Audio/Source", "Audio/Source/Virtual"):
        return Source.MIC
    if kind not in ("Video/Source", "Video/Source/Virtual"):
        return None
    # xdg-desktop-portal-wlr publishes the shared output as a video source too.
    if props.get("media.role") in ("Screen", "ScreenCast") or any(
        str(props.get(key, "")).startswith(("xdpw-stream-", "xdg-desktop-portal-wlr"))
        for key in ("media.name", "node.name", "application.name")
    ):
        return Source.SCREEN
    return Source.CAMERA


@dataclass(frozen=True)
class Sink:
    ident: int
    serial: int
    name: str
    detail: str
    generation: int = 0


def sink(item: Change, generation: int) -> Sink | None:
    info = item.get("info")
    if not info or info.get("state") == "error":
        return None
    props = info.get("props", {})
    serial = props.get("object.serial")
    if props.get("media.class") != "Audio/Sink" or not isinstance(serial, int):
        return None
    name = str(
        props.get("node.description")
        or props.get("node.nick")
        or props.get("node.name")
        or f"Output {item['id']}"
    )
    api = str(props.get("device.api", ""))
    nick = str(props.get("node.nick") or "")
    detail = nick if nick and nick != name else {"bluez5": "Bluetooth", "alsa": "ALSA"}.get(api, "")
    return Sink(item["id"], serial, name, detail, generation)


@dataclass(frozen=True)
class Snapshot:
    sources: frozenset[Source]
    sinks: tuple[Sink, ...]
    levels: dict[int, object]
    inputs: dict[int, object]
    routing_revision: int


def changes(lines: Iterable[str], generation: int) -> Iterator[Snapshot]:
    """pw-dump -m emits an initial array, then arrays of changed or removed objects."""
    active: dict[int, Source] = {}
    sinks: dict[int, Sink] = {}
    levels: dict[int, object] = {}
    inputs: dict[int, object] = {}
    routing_revision = 0
    routing_id: int | None = None
    batch: list[str] = []
    last: Snapshot | None = None
    for line in lines:
        batch.append(line)
        if not line.startswith("]"):
            continue
        updates: list[Change] = json.loads("".join(batch))
        batch.clear()
        for item in updates:
            ident = item["id"]
            # A deleted default can be omitted from a delta, even when it
            # contains other keys. Recheck both routes on any change to
            # WirePlumber's default metadata object, including its removal.
            if item.get("type") == "PipeWire:Interface:Metadata":
                if item.get("props", {}).get("metadata.name") == "default":
                    routing_id = ident
                if ident == routing_id:
                    routing_revision += 1
                continue
            if ident == routing_id:
                routing_id = None
                routing_revision += 1
            info = item.get("info")
            levels.pop(ident, None)
            inputs.pop(ident, None)
            if info is None:
                active.pop(ident, None)
                sinks.pop(ident, None)
            elif item.get("type") == "PipeWire:Interface:Node":
                # Compare only control properties. wpctl remains authoritative
                # for the volume curve, default policy and write verification.
                props = info.get("params", {}).get("Props", [])
                if output := sink(item, generation):
                    levels[ident] = [
                        (p.get("mute"), p.get("channelVolumes"), p.get("volume")) for p in props
                    ]
                    sinks[ident] = output
                else:
                    sinks.pop(ident, None)
                if info.get("props", {}).get("media.class") in ("Audio/Source", "Audio/Source/Virtual"):
                    inputs[ident] = [p.get("mute") for p in props]
                if device := source(info):
                    active[ident] = device
                else:
                    active.pop(ident, None)
        state = Snapshot(
            frozenset(active.values()),
            tuple(sinks.values()),
            levels.copy(),
            inputs.copy(),
            routing_revision,
        )
        if state != last:
            yield state
            last = state


def direct_recorder(proc: str | os.PathLike[str] = "/proc") -> bool:
    """These Wayland recorders use compositor protocols directly, outside PipeWire.

    This runs every second. Any process can exec a recorder, so every scan reads
    all names. Paths relative to one descriptor keep each read to three calls.
    """
    root = os.open(proc, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for pid in os.listdir(root):
            if not pid.isdecimal():
                continue
            try:
                comm = os.open(f"{pid}/comm", os.O_RDONLY, dir_fd=root)
                try:
                    name = os.read(comm, 16)
                finally:
                    os.close(comm)
                if name in RECORDERS and os.stat(pid, dir_fd=root).st_uid == os.getuid():
                    return True
            except OSError:  # The process can exit between enumeration and inspection.
                continue
        return False
    finally:
        os.close(root)


class PipeWire:
    """Keep a single subscription and reconnect after a media service restart."""

    command = ("pw-dump", "--monitor", "--no-colors")

    def __init__(self, notify: Callable[[Snapshot | None], object]) -> None:
        self.sinks: tuple[Sink, ...] | None = None
        self.generation = 0
        self.notify = notify
        self.closed = threading.Event()
        self.process: subprocess.Popen[str] | None = None
        self.thread = threading.Thread(target=self.listen, daemon=True)
        self.thread.start()

    def parse(self, lines: Iterable[str]) -> Iterator[Snapshot]:
        return changes(lines, self.generation)

    def listen(self) -> None:
        while not self.closed.is_set():
            try:
                with subprocess.Popen(
                    self.command,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    errors="replace",
                ) as process:
                    self.process = process
                    assert process.stdout
                    try:
                        if self.closed.is_set():
                            return
                        for state in self.parse(process.stdout):
                            self.sinks = state.sinks
                            self.notify(state)
                    finally:
                        process.terminate()
                        self.process = None
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                # An incomplete or malformed stream is unavailable until reconnect.
                pass
            if not self.closed.is_set():
                self.sinks = None
                self.generation += 1
                self.notify(None)
            self.closed.wait(5)

    def stop(self) -> None:
        self.closed.set()
        if process := self.process:
            process.terminate()
        self.thread.join(timeout=1)
