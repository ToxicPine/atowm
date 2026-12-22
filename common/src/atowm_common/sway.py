"""Sway IPC and window traversal for desktop and headless sessions."""

from __future__ import annotations

import json
import socket
import struct
import time
from collections.abc import Iterator
from contextlib import suppress
from typing import Any, Literal, TypedDict, overload

from atowm_common.protocol import OutcomeUnknown


class OriginTag(TypedDict):
    """Where a window came from, as shown at the end of its title."""

    open: bool
    label: str
    named: bool  # False once only the arrow fits.
    visible: bool
    rect: dict[str, int]


class Node(TypedDict, total=False):
    id: int
    pid: int
    atowm_close_id: int
    atowm_origin: OriginTag
    type: str
    layout: str
    name: str
    nodes: list[Node]
    floating_nodes: list[Node]
    focus: list[int]
    focused: bool
    visible: bool
    output: str
    app_id: str
    foreign_toplevel_identifier: str | None
    rect: dict[str, int]
    window_rect: dict[str, int]
    deco_rect: dict[str, int]
    border: str
    current_border_width: int


class Input(TypedDict, total=False):
    type: str
    xkb_layout_names: list[str | None]
    xkb_active_layout_index: int


class Output(TypedDict, total=False):
    name: str
    active: bool
    power: bool
    model: str | None
    serial: str | None
    rect: dict[str, int]


class Reply(TypedDict, total=False):
    success: bool
    error: str


# Sway uses the i3 IPC header with native byte order and no alignment.
_HEADER = struct.Struct("=6sII")
_MAGIC = b"i3-ipc"
_TYPES = {"command": 0, "get_workspaces": 1, "get_outputs": 3, "get_tree": 4, "get_inputs": 100}
_SUBSCRIBE = 2
_EVENT = 1 << 31
_MAX_REPLY = 32 * 1024 * 1024


type Response = Node | list[Node] | list[Output] | list[Input] | list[Reply]

_socket: str | None = None


def use(path: str) -> None:
    """Choose the compositor for this process. Call once, before the first request."""
    global _socket
    _socket = path


def _compositor() -> str:
    if _socket is None:
        raise ValueError("No Sway socket selected")
    return _socket


class _NotSent(OSError):
    """The compositor could not have received the request."""


def _remaining(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Sway IPC timed out")
    return remaining


def _connect(channel: socket.socket, path: str, deadline: float) -> None:
    # A full Linux AF_UNIX listen queue returns EAGAIN even in timeout mode.
    # Only connection setup can be retried safely.
    while True:
        channel.settimeout(_remaining(deadline))
        try:
            channel.connect(path)
            return
        except BlockingIOError:
            time.sleep(min(0.005, _remaining(deadline)))


def _receive(channel: socket.socket, size: int, deadline: float | None) -> bytearray:
    data = bytearray(size)
    view = memoryview(data)
    while view:
        channel.settimeout(None if deadline is None else _remaining(deadline))
        count = channel.recv_into(view)
        if not count:
            raise ValueError("Truncated Sway IPC reply")
        view = view[count:]
    return data


def _send(channel: socket.socket, kind: int, payload: bytes) -> None:
    channel.sendall(_HEADER.pack(_MAGIC, len(payload), kind) + payload)


def _message(channel: socket.socket, deadline: float | None) -> tuple[int, bytearray]:
    magic, length, kind = _HEADER.unpack(_receive(channel, _HEADER.size, deadline))
    if magic != _MAGIC or length > _MAX_REPLY:
        raise ValueError("Invalid Sway IPC header")
    return kind, _receive(channel, length, deadline)


def _request(path: str, kind: int, payload: bytes) -> Response:
    # One socket per request avoids sharing frames between GTK and worker threads.
    # Fragments of a large tree share one deadline, even on a stalled compositor.
    deadline = time.monotonic() + 3
    with socket.socket(socket.AF_UNIX) as channel:
        try:
            _connect(channel, path, deadline)
            channel.settimeout(_remaining(deadline))
        except OSError as error:
            raise _NotSent(str(error)) from error
        _send(channel, kind, payload)
        reply, body = _message(channel, deadline)
    if reply != kind:
        raise ValueError("Invalid Sway IPC header")
    data = json.loads(body)
    if kind == _TYPES["get_tree"]:
        if not isinstance(data, dict):
            raise ValueError("Invalid Sway tree")
    elif not isinstance(data, list) or not all(isinstance(node, dict) for node in data):
        raise ValueError("Invalid Sway response")
    elif kind == _TYPES["command"] and (
        not data or any(type(result.get("success")) is not bool for result in data)
    ):
        raise ValueError("Invalid Sway acknowledgement")
    return data


@overload
def query(kind: Literal["get_tree"]) -> Node: ...
@overload
def query(kind: Literal["get_workspaces"]) -> list[Node]: ...
@overload
def query(kind: Literal["get_outputs"]) -> list[Output]: ...
@overload
def query(kind: Literal["get_inputs"]) -> list[Input]: ...
@overload
def query(kind: Literal["command"], *args: str) -> list[Reply]: ...


def query(kind: str, *args: str) -> Response:
    payload = " ".join(args).encode()
    if b"\0" in payload:
        raise ValueError("Embedded NUL in Sway command")
    return _request(_compositor(), _TYPES[kind], payload)


class Subscription:
    """Stream events over one socket. close() ends the iteration from any thread."""

    def __init__(self, *events: str) -> None:
        self.channel = socket.socket(socket.AF_UNIX)
        try:
            deadline = time.monotonic() + 3
            _connect(self.channel, _compositor(), deadline)
            _send(self.channel, _SUBSCRIBE, json.dumps(events).encode())
            kind, body = _message(self.channel, deadline)
            if kind != _SUBSCRIBE or json.loads(body) != {"success": True}:
                raise ValueError("Sway rejected the event subscription")
        except BaseException:
            self.channel.close()
            raise

    def __enter__(self) -> Subscription:
        return self

    def __exit__(self, *_: object) -> None:
        self.channel.close()

    def __iter__(self) -> Iterator[dict[str, Any]]:
        while True:
            # Events have no deadline. A quiet desktop can send nothing for hours.
            kind, body = _message(self.channel, None)
            event = json.loads(body)
            if not kind & _EVENT or not isinstance(event, dict):
                raise ValueError("Invalid Sway event")
            yield event

    def close(self) -> None:
        # Closing the descriptor would not wake a thread that is blocked on it.
        with suppress(OSError):
            self.channel.shutdown(socket.SHUT_RDWR)


def command(text: str) -> None:
    for result in query("command", text):
        if not result["success"]:
            raise ValueError(result.get("error", "Sway rejected command"))


def edit(text: str) -> None:
    """One scoped command must yield one explicit acknowledgement."""
    try:
        replies = query("command", text)
    except _NotSent:
        raise
    except (OSError, ValueError) as error:
        raise OutcomeUnknown("Lost Sway reply. Inspect the tree before retrying.") from error
    match replies:
        case [{"success": True}]:
            return
        case [{"success": False} as result]:
            raise ValueError(result.get("error", "Sway rejected the edit"))
        case _:
            raise OutcomeUnknown("Unexpected Sway reply. Inspect the tree before retrying.")


def nodes(root: Node) -> Iterator[Node]:
    yield root
    for key in ("nodes", "floating_nodes"):
        for child in root.get(key, []):
            yield from nodes(child)


def windows(root: Node) -> list[Node]:
    return [node for node in nodes(root) if node.get("pid")]
