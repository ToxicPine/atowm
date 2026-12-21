"""Sway IPC and window traversal for desktop and headless sessions."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Iterator
from typing import Literal, TypedDict, overload

from atowm_common.protocol import OutcomeUnknown


class Node(TypedDict, total=False):
    id: int
    pid: int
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


class Reply(TypedDict, total=False):
    success: bool
    error: str


@overload
def query(kind: Literal["get_tree"]) -> Node: ...
@overload
def query(kind: Literal["get_workspaces"]) -> list[Node]: ...
@overload
def query(kind: Literal["command"], *args: str) -> list[Reply]: ...


def query(kind: str, *args: str) -> Node | list[Node] | list[Reply]:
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
