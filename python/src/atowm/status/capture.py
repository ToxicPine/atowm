"""Observe capture sources without opening devices or requesting their contents."""

from __future__ import annotations

import json
import os
import subprocess
import threading
from collections.abc import Callable, Iterable, Iterator
from enum import StrEnum
from pathlib import Path
from typing import TypedDict


class Source(StrEnum):
    SCREEN = "Screen capture"
    MIC = "Microphone"
    CAMERA = "Camera"


class Info(TypedDict, total=False):
    state: str
    props: dict[str, object]


class Change(TypedDict, total=False):
    id: int
    type: str
    info: Info | None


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


def changes(lines: Iterable[str]) -> Iterator[frozenset[Source]]:
    """pw-dump -m emits an initial array, then arrays of changed or removed objects."""
    active: dict[int, Source] = {}
    batch: list[str] = []
    last: frozenset[Source] | None = None
    for line in lines:
        batch.append(line)
        if not line.startswith("]"):
            continue
        updates: list[Change] = json.loads("".join(batch))
        batch.clear()
        for item in updates:
            ident = item["id"]
            info = item.get("info")
            if info is None:
                active.pop(ident, None)
            elif item.get("type") == "PipeWire:Interface:Node":
                if device := source(info):
                    active[ident] = device
                else:
                    active.pop(ident, None)
        state = frozenset(active.values())
        if state != last:
            yield state
            last = state


def direct_recorder(proc: Path = Path("/proc")) -> bool:
    """These Wayland recorders use compositor protocols directly, outside PipeWire."""
    uid = os.getuid()
    try:
        processes = list(proc.iterdir())
    except OSError:
        return False
    for pid in processes:
        if not pid.name.isdecimal():
            continue
        try:
            if pid.stat().st_uid == uid and (pid / "comm").read_bytes().strip() in (
                b"wf-recorder",
                b"wl-screenrec",
            ):
                return True
        except OSError:  # The process can exit between enumeration and inspection.
            continue
    return False


class PipeWire:
    """Keep a single subscription and reconnect after a media service restart."""

    def __init__(self, notify: Callable[[frozenset[Source] | None], object]) -> None:
        self.notify = notify
        self.closed = threading.Event()
        self.process: subprocess.Popen[str] | None = None
        self.thread = threading.Thread(target=self.listen, daemon=True)
        self.thread.start()

    def listen(self) -> None:
        while not self.closed.is_set():
            try:
                with subprocess.Popen(
                    ["pw-dump", "--monitor", "--no-colors"],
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
                        for state in changes(process.stdout):
                            self.notify(state)
                    finally:
                        process.terminate()
                        self.process = None
            except (OSError, ValueError):
                pass
            if not self.closed.is_set():
                self.notify(None)
            self.closed.wait(5)

    def stop(self) -> None:
        self.closed.set()
        if process := self.process:
            process.terminate()
        self.thread.join(timeout=1)
