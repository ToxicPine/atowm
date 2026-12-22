"""Private, read-only session events. One JSON document per Unix sequenced packet."""

import json
import socket
import time
from collections.abc import Iterator
from hashlib import blake2s
from pathlib import Path

MAX_PACKET = 128 * 1024
TOPICS = {"notifications", "quiet", "battery", "volume", "capture", "network"}


def event_path(runtime: Path, display: str) -> Path:
    # WAYLAND_DISPLAY may itself be an absolute path.
    key = blake2s(str(runtime / display).encode(), digest_size=8).hexdigest()
    return runtime / f"atowm-events-{key}"


def decode(data: bytes) -> tuple[float, dict]:
    if not data or len(data) > MAX_PACKET:
        raise ValueError
    packet = json.loads(data)
    if not isinstance(packet, dict):
        raise ValueError
    when = packet.pop("time")
    if not isinstance(when, (int, float)) or not 0 <= when <= time.monotonic():
        raise ValueError
    name = packet["event"]
    if name == "shell":
        state = packet["state"]
        if not isinstance(state, dict) or not TOPICS.issuperset(state):
            raise ValueError
    elif name in TOPICS:
        state = {name: packet["value"]}
    else:
        raise ValueError
    # An output-filtering reader must be able to inspect every card safely.
    cards = state.get("notifications", [])
    if not isinstance(cards, list) or not all(isinstance(card, dict) for card in cards):
        raise ValueError
    return when, packet


class Reader:
    """A slow or disconnected reader resumes from a complete snapshot."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.connection: socket.socket | None = None
        self.retry = 0.0

    def close(self) -> None:
        if self.connection:
            self.connection.close()
            self.connection = None

    def connect(self) -> None:
        if self.connection or time.monotonic() < self.retry:
            return
        self.retry = time.monotonic() + 2
        client = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        client.setblocking(False)
        try:
            client.connect(str(self.path))
        except OSError:
            client.close()
            return
        self.connection = client

    def updates(self) -> Iterator[tuple[float, dict]]:
        while self.connection:
            try:
                update = decode(self.connection.recv(MAX_PACKET + 1))
            except BlockingIOError:
                return
            except (OSError, ValueError, TypeError, KeyError, RecursionError):
                self.close()
                yield time.monotonic(), {"event": "shell", "state": {}}
                return
            yield update
