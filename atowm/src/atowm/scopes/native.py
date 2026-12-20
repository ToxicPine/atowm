"""Address native windows without switching workspaces or moving the pointer."""

import re

from atowm.model import Task
from atowm.scopes.desktop import WINDOW_OPERATIONS
from atowm.scopes.protocol import EDITS, Request, parse_request
from atowm.session import sway

# Other actions can change focus or move a window onto another output.
BACKGROUND = {"kill", "split h", "split v", "layout tabbed", "layout toggle split"}


def gesture(req: Request) -> str:
    """Encode only key names or integers in Sway syntax, never literal text."""
    if req["op"] == "click":
        x, y = req["x"], req["y"]
        if not (0 <= x < 2**31 and 0 <= y < 2**31):
            raise ValueError("Expected non-negative window coordinates")
        return f"click {x} {y}"
    if req["op"] == "type":
        text = req["value"]
        if not text.isprintable() or not 1 <= len(text) <= 256:
            raise ValueError("Expected 1–256 printable characters")
        keys = [f"U{ord(char):04X}" for char in text]
    else:
        keys = req["command"]
        if not 1 <= len(keys) <= 256 or any(
            not re.fullmatch(r"[a-zA-Z0-9_+]{1,64}", key) for key in keys
        ):
            raise ValueError("Expected 1–256 XKB key names")
    return "key " + " ".join(keys)


def selector(task: Task, target: int) -> str:
    if type(target) is not int or not 0 < target < 2**32:
        raise ValueError("Invalid window ID")
    return f'[con_id={target} workspace="^{sway.workspace(task)}$"]'


def operate(task: Task, req: Request) -> str | None:
    target = req["window"]
    # Sway checks both criteria in the same dispatch that delivers the gesture.
    scope = selector(task, target)
    if req["op"] in EDITS:
        # Validate even for direct callers before interpolating any Sway syntax.
        parse_request(req)
        match req["op"]:
            case "swap":
                command = f"atowm_swap {req['other']}"
            case "place":
                command = f"atowm_place {req['position']} {req['anchor']}"
            case _:
                command = f"atowm_resize {req['percent']}"
        sway.edit(f"{scope} {command}")
        return None
    if req["op"] in ("key", "type", "click"):
        sway.command(f"{scope} atowm_input {gesture(req)}")
        return None

    tree = sway.subtree(task)
    window = next((w for w in sway.windows(tree) if w["id"] == target), None)
    if not window:
        raise ValueError("Window is outside this workspace or has closed")
    if req["op"] == "capture":
        identifier = window.get("foreign_toplevel_identifier")
        if not identifier:
            raise ValueError("Window capture unavailable")
        return identifier
    action = req["action"]
    if action not in WINDOW_OPERATIONS:
        raise ValueError("Invalid window action")
    if action not in BACKGROUND and not sway.focus_path(tree):
        raise ValueError("Focus this workspace before using this action")
    sway.command(f"{scope} {action}")
    return None
