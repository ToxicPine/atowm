"""Sway IPC and native window placement."""

from __future__ import annotations

import json
import re
import subprocess
import threading
from collections.abc import Callable
from typing import TypedDict

from atowm_common.protocol import OutcomeUnknown
from atowm_common.sway import Node as Node
from atowm_common.sway import command as command
from atowm_common.sway import nodes as nodes
from atowm_common.sway import query as query
from atowm_common.sway import windows as windows

from atowm.model import Task


class Event(TypedDict, total=False):
    change: str
    binding: dict[str, str]
    current: Node
    container: Node


def workspace(task: Task) -> str:
    if not re.fullmatch("[0-9a-f]{12}", task.id):
        raise ValueError("Invalid task ID")
    return "atowm-" + task.id


def switch(task: Task) -> None:
    command("workspace --no-auto-back-and-forth " + workspace(task))


def adopt(node: Node, task: Task) -> None:
    # Sway supplies numbered names at startup. For arbitrary external
    # names, avoid putting command syntax or variable references into IPC.
    name = node["name"]
    if re.fullmatch(r'[^"\\$]+', name) and name.lower() not in ("to", "number"):
        command(f'rename workspace "{name}" to {workspace(task)}')
    elif node["focused"]:
        command("rename workspace to " + workspace(task))
    elif node["visible"]:
        focused = next((w["output"] for w in query("get_workspaces") if w["focused"]), "")
        if not all(re.fullmatch(r"[\w.-]+", o) for o in (focused, node["output"])):
            raise ValueError("Invalid output name")
        command(
            f"focus output {node['output']}; rename workspace to {workspace(task)}; "
            f"focus output {focused}"
        )
    else:
        # Only populated desktops survive off screen.
        root = next((n for n in nodes(query("get_tree")) if n["id"] == node["id"]), Node())
        clients = windows(root)
        if not clients:
            raise ValueError("The desktop has disappeared")
        command(f"[con_id={clients[0]['id']}] rename workspace to {workspace(task)}")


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


def subtree(task: Task) -> Node:
    name = workspace(task)
    return next(
        (n for n in nodes(query("get_tree")) if n["type"] == "workspace" and n["name"] == name), Node()
    )


def focus_path(root: Node) -> list[Node]:
    """Return the focused ancestry, including any floating container."""
    if root.get("focused"):
        return [root]
    for child in root.get("nodes", []) + root.get("floating_nodes", []):
        path = focus_path(child)
        if path:
            return [root, *path]
    return []


def prepare_tab() -> int | None:
    """Wrap just the focused tile, or reuse its existing title strip."""
    path = focus_path(query("get_tree"))
    if len(path) < 2 or path[-1]["type"] not in ("con", "floating_con"):
        return None
    parent, target = path[-2:]
    if parent["layout"] != "tabbed" or target in parent.get("floating_nodes", []):
        # 'layout tabbed' alone would combine *all* the adjacent panes.
        command(f"[con_id={target['id']}] split h, layout tabbed")
    return target["id"]


def tab_group(root: Node) -> tuple[Node, Node] | None:
    """Identify the nearest populated tab strip and its selected child."""
    path = focus_path(root)
    for i in range(len(path) - 2, -1, -1):
        group, tab = path[i : i + 2]
        tabs = group["nodes"]
        if group["layout"] == "tabbed" and len(tabs) > 1 and tab in tabs:
            return group, tab
    return None


def focus_tab(target: Node) -> None:
    # Return to the last focused window inside a split tab.
    while target["nodes"]:
        children = {child["id"]: child for child in target["nodes"]}
        target = next((children[k] for k in target["focus"] if k in children), target["nodes"][0])
    command(f"[con_id={target['id']}] focus")


def close_tab() -> None:
    if selection := tab_group(query("get_tree")):
        _, tab = selection
        # Closing a title must never kill the entire subtree it represents.
        if tab.get("pid") and tab.get("focused"):
            command(f"[con_id={tab['id']}] kill")


def place_tab(root: Node, anchor_id: int, window_id: int) -> None:
    """Recover the intended group if focus moved during client startup."""
    for group in nodes(root):
        if group.get("layout") != "tabbed":
            continue
        ids = {child["id"] for child in group["nodes"]}
        if anchor_id not in ids:
            continue
        if window_id not in ids and group["type"] == "con":
            # Sway moves to marks, not container IDs. An underscore hides
            # the temporary mark, and --add preserves the user's marks.
            mark = f"_atowm_tab_{window_id}"
            command(
                f"[con_id={group['id']}] mark --add {mark}; "
                f"[con_id={window_id}] move container to mark {mark}; "
                f"[con_id={group['id']}] unmark {mark}"
            )
        return


class Events:
    def __init__(
        self,
        dispatch: Callable[[Callable[[Event], None], Event], object],
        handler: Callable[[Event], None],
    ) -> None:
        # One long-lived subscription. No desktop polling, including when idle.
        self.process = subprocess.Popen(
            [
                "swaymsg",
                "-r",
                "-m",
                "-t",
                "subscribe",
                '["workspace","output","binding","window","shutdown"]',
            ],
            stdout=subprocess.PIPE,
        )

        def listen() -> None:
            assert self.process.stdout is not None
            for line in self.process.stdout:
                dispatch(handler, json.loads(line))

        threading.Thread(target=listen, daemon=True).start()

    def close(self) -> None:
        self.process.terminate()
        self.process.wait()
