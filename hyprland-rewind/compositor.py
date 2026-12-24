"""What the recorder needs to know about Hyprland. The rest of it is in ../sway-rewind."""

import json
import os
import socket
from pathlib import Path

NAME = "Hyprland"
COMMAND = "hyprland-rewind"
# A capture requested after half a second of quiet makes Hyprland repaint the whole monitor. One
# that is already waiting costs nothing until the monitor next changes.
WATCH = True

TIMEOUT = 2
_socket: Path | None = None


def _running(instance: Path) -> bool:
    """Whether the compositor is alive and, if one is chosen, serves this Wayland display."""
    try:
        pid, display = (instance / "hyprland.lock").read_text().split()
        os.kill(int(pid), 0)
    except (OSError, ValueError):
        return False
    chosen = os.getenv("WAYLAND_DISPLAY")
    return not chosen or Path(chosen).name == display


def connect(runtime: Path) -> None:
    global _socket
    signature = os.getenv("HYPRLAND_INSTANCE_SIGNATURE")
    if not signature:
        # A crash leaves its folder behind, so look for the instances that still run.
        found = [path.name for path in (runtime / "hypr").glob("*") if _running(path)]
        if len(found) != 1:
            raise ValueError(
                f"Found {len(found)} Hyprland sessions. Set HYPRLAND_INSTANCE_SIGNATURE to select one"
            )
        signature = found[0]
    _socket = runtime / "hypr" / signature / ".socket.sock"


def _query(*requests: str) -> list:
    """Hyprland answers a batch between two events, so the replies describe one moment."""
    if _socket is None:
        raise ValueError("No Hyprland socket selected")
    with socket.socket(socket.AF_UNIX) as channel:
        channel.settimeout(TIMEOUT)
        channel.connect(str(_socket))
        channel.sendall(f"[[BATCH]]{';'.join(f'j/{name}' for name in requests)}".encode())
        chunks = []
        while chunk := channel.recv(1 << 16):
            chunks.append(chunk)
    text = b"".join(chunks).decode(errors="replace")
    decoder, replies, at = json.JSONDecoder(), [], 0
    for _ in requests:
        while text[at:at + 1].isspace():
            at += 1
        reply, at = decoder.raw_decode(text, at)
        replies.append(reply)
    return replies


def desktop(output: str | None) -> tuple[dict, dict[str, dict]]:
    """Map visible Hyprland windows to Wayland handles. Geometry is in logical pixels."""
    monitors, clients, active = _query("monitors", "clients", "activewindow")
    outputs = {}
    shown = {}
    for monitor in monitors:
        if output and monitor["name"] != output:
            continue
        width, height = monitor["width"], monitor["height"]
        if monitor["transform"] % 2:  # A quarter turn.
            width, height = height, width
        scale = monitor["scale"]
        outputs[monitor["name"]] = {
            "workspace": monitor["activeWorkspace"]["name"],
            "rect": {
                "x": monitor["x"], "y": monitor["y"],
                "width": round(width / scale), "height": round(height / scale),
            },
        }
        workspaces = {monitor["activeWorkspace"]["id"]}
        if special := monitor["specialWorkspace"]["id"]:
            workspaces.add(special)
        shown[monitor["id"]] = monitor["name"], workspaces
    windows = {}
    for client in clients:
        name, workspaces = shown.get(client["monitor"], (None, set()))
        # `visible` is false for the other windows of a group and those below a fullscreen one.
        if not name or not client["mapped"] or client["hidden"] or not client["visible"]:
            continue
        if not client["pinned"] and client["workspace"]["id"] not in workspaces:
            continue
        # Hyprland's identifier in the toplevel list, which stays the same for the window's lifetime.
        identifier = client["stableId"]
        (x, y), (width, height) = client["at"], client["size"]
        windows[identifier] = {
            "id": int(identifier, 16), "app": client["class"], "title": client["title"],
            "output": name, "focused": client["address"] == active.get("address"),
            "floating": client["floating"],
            "rect": {"x": x, "y": y, "width": width, "height": height},
        }
    return outputs, windows
