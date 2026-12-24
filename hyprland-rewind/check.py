"""Check session selection and the window list against replies in Hyprland's format.

Hyprland needs a graphics device, which the build sandbox lacks. ../sway-rewind/check.py covers
capture and recording, which are the same code.
"""

import json
import os
import socket
import subprocess
import sys
import threading
from pathlib import Path

sys.path.insert(0, sys.argv[1])
import compositor

GONE = subprocess.Popen(["true"])
GONE.wait()


def instance(runtime: Path, name: str, pid: int, display: str) -> Path:
    path = runtime / "hypr" / name
    path.mkdir(parents=True)
    (path / "hyprland.lock").write_text(f"{pid}\n{display}\n")
    return path


def serve(path: Path, replies: dict[str, object]) -> None:
    listener = socket.socket(socket.AF_UNIX)
    listener.bind(str(path / ".socket.sock"))
    listener.listen()

    def answer() -> None:
        while True:
            channel, _ = listener.accept()
            with channel:
                names = channel.recv(4096).decode().removeprefix("[[BATCH]]").split(";")
                channel.sendall("\n\n\n".join(
                    json.dumps(replies[name.removeprefix("j/")], ensure_ascii=False, indent=4) for name in names
                ).encode())

    threading.Thread(target=answer, daemon=True).start()


def monitor(number: int, name: str, x: int, scale: float, transform: int, special: int) -> dict:
    return {
        "id": number, "name": name, "width": 2560, "height": 1440, "x": x, "y": 0, "scale": scale,
        "transform": transform, "activeWorkspace": {"id": number + 1, "name": str(number + 1)},
        "specialWorkspace": {"id": special, "name": "special:notes" if special else ""},
    }


def client(number: int, screen: int, workspace: int, **changes: object) -> dict:
    return {
        "address": f"0x{number}", "stableId": f"1800000{number:x}", "class": "foot", "title": f"café {number}",
        "monitor": screen, "workspace": {"id": workspace, "name": ""}, "at": [10 * number, 20],
        "size": [300, 200], "mapped": True, "hidden": False, "visible": True, "pinned": False,
        "floating": False, **changes,
    }


def refused(runtime: Path) -> str:
    try:
        compositor.connect(runtime)
    except ValueError as error:
        return str(error)
    raise AssertionError("A session was selected")


runtime = Path(os.environ["XDG_RUNTIME_DIR"])
for variable in ("HYPRLAND_INSTANCE_SIGNATURE", "WAYLAND_DISPLAY"):
    os.environ.pop(variable, None)

instance(runtime, "crashed", GONE.pid, "wayland-1")
assert refused(runtime).startswith("Found 0 Hyprland sessions")
first = instance(runtime, "first", os.getpid(), "wayland-1")
serve(first, {
    "monitors": [monitor(0, "DP-1", 0, 1.6, 0, -98), monitor(1, "HDMI-A-1", 1600, 2, 1, 0)],
    "clients": [
        client(1, 0, 1),
        client(2, 0, 7),  # On a hidden workspace.
        client(3, 0, 7, pinned=True, floating=True),
        client(4, 0, -98),  # On the open special workspace.
        client(5, 0, 1, hidden=True),  # Behind another window of its group.
        client(6, 0, 1, visible=False),
        client(7, 0, 1, mapped=False),
        client(10, 1, 2),
        client(11, -1, 1),  # Its monitor was unplugged.
    ],
    "activewindow": {"address": "0x10"},
})
compositor.connect(runtime)
outputs, windows = compositor.desktop(None)
assert outputs == {
    "DP-1": {"workspace": "1", "rect": {"x": 0, "y": 0, "width": 1600, "height": 900}},
    "HDMI-A-1": {"workspace": "2", "rect": {"x": 1600, "y": 0, "width": 720, "height": 1280}},
}, outputs
assert list(windows) == ["18000001", "18000003", "18000004", "1800000a"], windows
assert windows["1800000a"] == {
    "id": 0x1800000A, "app": "foot", "title": "café 10", "output": "HDMI-A-1", "focused": True,
    "floating": False, "rect": {"x": 100, "y": 20, "width": 300, "height": 200},
}, windows
assert not windows["18000001"]["focused"] and windows["18000003"]["floating"]
outputs, windows = compositor.desktop("HDMI-A-1")
assert list(outputs) == ["HDMI-A-1"] and list(windows) == ["1800000a"]
assert compositor.desktop("DP-9") == ({}, {})

# With two sessions, the Wayland display or the signature selects one.
instance(runtime, "second", os.getpid(), "wayland-2")
assert refused(runtime).startswith("Found 2 Hyprland sessions")
os.environ["WAYLAND_DISPLAY"] = str(runtime / "wayland-1")
compositor.connect(runtime)
assert compositor.desktop(None)[0]
del os.environ["WAYLAND_DISPLAY"]
os.environ["HYPRLAND_INSTANCE_SIGNATURE"] = "first"
compositor.connect(runtime)
assert compositor.desktop(None)[0]
