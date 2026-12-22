"""Sway IPC and window traversal for desktop and headless sessions."""

from __future__ import annotations

import json
import os
import socket
import struct
import subprocess
import time
from collections.abc import Iterator
from typing import Literal, TypedDict, overload

from atowm_common.protocol import OutcomeUnknown


class Node(TypedDict, total=False):
    id: int
    pid: int
    atowm_close_requested: bool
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


class Reply(TypedDict, total=False):
    success: bool
    error: str


# Sway uses the i3 IPC header with native byte order and no alignment.
_HEADER = struct.Struct("=6sII")
_TYPES = {"command": 0, "get_workspaces": 1, "get_tree": 4, "get_inputs": 100}
_MAX_REPLY = 32 * 1024 * 1024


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


def _receive(channel: socket.socket, size: int, deadline: float) -> bytearray:
    data = bytearray(size)
    view = memoryview(data)
    while view:
        channel.settimeout(_remaining(deadline))
        count = channel.recv_into(view)
        if not count:
            raise ValueError("Truncated Sway IPC reply")
        view = view[count:]
    return data


def _request(path: str, kind: int, payload: bytes) -> Node | list[Node] | list[Input] | list[Reply]:
    # One socket per request avoids sharing frames between GTK and worker threads.
    # Fragments of a large tree share one deadline, even on a stalled compositor.
    deadline = time.monotonic() + 3
    with socket.socket(socket.AF_UNIX) as channel:
        try:
            _connect(channel, path, deadline)
            channel.settimeout(_remaining(deadline))
        except OSError as error:
            raise _NotSent(str(error)) from error
        channel.sendall(_HEADER.pack(b"i3-ipc", len(payload), kind) + payload)
        header = _receive(channel, _HEADER.size, deadline)
        magic, length, reply = _HEADER.unpack(header)
        if magic != b"i3-ipc" or reply != kind or length > _MAX_REPLY:
            raise ValueError("Invalid Sway IPC header")
        data = json.loads(_receive(channel, length, deadline))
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
def query(kind: Literal["get_inputs"]) -> list[Input]: ...
@overload
def query(kind: Literal["command"], *args: str) -> list[Reply]: ...


def query(kind: str, *args: str) -> Node | list[Node] | list[Input] | list[Reply]:
    if path := os.getenv("SWAYSOCK"):
        payload = " ".join(args).encode()
        if b"\0" in payload:
            raise ValueError("Embedded NUL in Sway command")
        return _request(path, _TYPES[kind], payload)
    # Only use swaymsg for discovery. Never replay a command after a lost reply.
    try:
        result = subprocess.run(["swaymsg", "-r", "-t", kind, *args], capture_output=True, timeout=3)
    except subprocess.TimeoutExpired as error:
        raise TimeoutError("Sway IPC timed out") from error
    # swaymsg exits 2 with a structured error from the compositor.
    if result.returncode and not (kind == "command" and result.returncode == 2 and result.stdout):
        raise ValueError(result.stderr.decode(errors="replace").strip() or "Sway IPC failed")
    return json.loads(result.stdout)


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
