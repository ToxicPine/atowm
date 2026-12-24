"""What the recorder needs to know about Sway. Another compositor replaces this file."""

import os
from pathlib import Path

from atowm_common import sway

NAME = "Sway"
COMMAND = "sway-rewind"
# A capture on wlroots completes with the window's next damage, however late it is requested.
WATCH = False


def connect(runtime: Path) -> None:
    path = os.getenv("SWAYSOCK")
    if not path:
        # Services can inherit WAYLAND_DISPLAY without SWAYSOCK. Never
        # guess which session to record if several compositors are running.
        sockets = [p for p in runtime.glob("sway-ipc.*.sock") if p.is_socket()]
        if len(sockets) != 1:
            raise ValueError(f"Found {len(sockets)} Sway sockets. Set SWAYSOCK to select a session")
        path = str(sockets[0])
    sway.use(path)


def desktop(output: str | None) -> tuple[dict, dict[str, dict]]:
    """Map visible Sway nodes to Wayland handles. Geometry is in logical pixels."""
    outputs = {}
    windows = {}
    for screen in sway.query("get_tree")["nodes"]:
        name = screen["name"]
        workspace = screen.get("current_workspace")
        if not workspace or (output and name != output):
            continue
        outputs[name] = {"workspace": workspace, "rect": screen["rect"]}
        for window in sway.windows(screen):
            if not window.get("visible"):
                continue
            rect, inner = window["rect"], window["window_rect"]
            identifier = window.get("foreign_toplevel_identifier")
            windows[identifier or f"unavailable-{window['id']}"] = {
                "id": window["id"], "app": window.get("app_id"), "title": window.get("name"),
                "output": name, "focused": window["focused"], "floating": window["type"] == "floating_con",
                "rect": {**inner, "x": rect["x"] + inner["x"], "y": rect["y"] + inner["y"]},
            }
    return outputs, windows
