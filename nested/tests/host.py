"""Run real host window-management operations on a throwaway virtual monitor."""

import json
import math
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from gi.repository import Gio, GLib

kde = sys.argv[1] == "kde"
runtime = Path(os.environ["XDG_RUNTIME_DIR"])
trace = Path("wayland.log")
bus = Gio.bus_get_sync(Gio.BusType.SESSION)


def call(
    name: str, path: str, interface: str, method: str, args: GLib.Variant | None = None
) -> tuple[object, ...]:
    return bus.call_sync(
        name, path, interface, method, args, None, Gio.DBusCallFlags.NONE, 3000
    ).unpack()


def kwin(action: str, name: str) -> None:
    script = Path(f"{name}.js").resolve()
    script.write_text('const win = workspace.windowList().find(w => w.caption === "atowm");\n' + action)
    service = ("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting")
    call(*service, "loadScript", GLib.Variant("(ss)", (str(script), name)))
    call(*service, "start")


def gnome_shortcut(modifier: int, key: int) -> None:
    # The virtual monitor has no keyboard. Use a temporary device on the private bus.
    name = "org.gnome.Mutter.RemoteDesktop"
    (path,) = call(name, "/org/gnome/Mutter/RemoteDesktop", name, "CreateSession")
    assert isinstance(path, str)
    session = (name, path, name + ".Session")
    call(*session, "Start")
    try:
        for symbol in (modifier, key, -key, -modifier):
            args = GLib.Variant("(ub)", (abs(symbol), symbol > 0))
            call(*session, "NotifyKeyboardKeysym", args)
            time.sleep(0.05)
    finally:
        call(*session, "Stop")


def set_scale(scale: float) -> None:
    if kde:
        subprocess.run(["kscreen-doctor", f"output.1.scale.{scale}"], check=True)
    else:
        subprocess.run(
            ["gdctl", "set", "-L", "-M", "Meta-0", "--primary", "--scale", str(scale)], check=True
        )


def presented(size: tuple[int, int], pixels: tuple[int, int]) -> bool:
    # Follow the host content surface, excluding the titlebar and inner apps.
    events = trace.read_text(errors="replace")
    target = re.search(r"get_viewport\(new id (wp_viewport#\d+), (wl_surface#\d+)\)", events)
    if not target:
        return False
    viewport, surface = target.groups()
    destination = f"{viewport}.set_destination({size[0]}, {size[1]})"
    _, _, frame = events.partition(destination)
    # Commit the new viewport before waiting for the first full-size buffer.
    _, _, frame = frame.partition(f"{surface}.commit()")
    buffer = re.search(rf"create_buffer\(new id (wl_buffer#\d+), 0, {pixels[0]}, {pixels[1]},", frame)
    return buffer is not None and f"{surface}.attach({buffer[1]}," in frame[buffer.end():]


def check_output(scale: float, width: int = 1120) -> None:
    deadline = time.monotonic() + 6
    size = None
    while time.monotonic() < deadline:
        time.sleep(0.05)
        sockets = list(runtime.glob("atowm-nested.*/sway-ipc.*.sock"))
        if not sockets or not list(runtime.glob("atowm-nested.*/at-*/control")):
            continue
        (sock,) = sockets
        (output,) = json.loads(subprocess.check_output(["swaymsg", "-s", str(sock), "-rt", "get_outputs"]))
        rect, mode = output["rect"], output["current_mode"]
        size = (rect["width"], rect["height"])
        # KWin can adjust the content height by a pixel when the frame changes scale.
        if output["scale"] != scale or size[0] != width:
            continue
        pixels = (math.ceil(size[0] * scale), math.ceil(size[1] * scale))
        assert pixels == (mode["width"], mode["height"])
        if not presented(size, pixels):
            continue
        print(f"Host scale {scale}, logical size {size}, buffer pixels {pixels}")
        return
    raise AssertionError(f"Expected scale {scale}, width={width}, last size {size}")


def exercise() -> None:
    env = {**os.environ, "WAYLAND_DEBUG": "client"}
    with trace.open("wb") as log, subprocess.Popen(["atowm-nested"], stderr=log, env=env) as app:
        try:
            check_output(1.0)
            set_scale(1.25)
            check_output(1.25)
            set_scale(1.5)
            check_output(1.5)
            if kde:
                kwin("win.frameGeometry = {x: 30, y: 40, width: 993, height: 681};", "resize")
                check_output(1.5, 993)
                kwin("win.closeWindow();", "close")
            else:
                gnome_shortcut(0xFFEB, 0xFF52)  # Super+Up
                check_output(1.5, 1280)
                gnome_shortcut(0xFFE9, 0xFFC1)  # Alt+F4
            assert app.wait(timeout=5) == 0
            assert not list(runtime.glob("atowm-nested.*"))
            events = trace.read_text(errors="replace")
            assert 'set_title("atowm")' in events
            assert re.search(r"xdg_toplevel#\d+\.close\(", events)
            if kde:
                assert re.search(r"zxdg_toplevel_decoration_v1#\d+\.configure\(2\)", events)
            else:
                assert "set_window_geometry(0, -" in events
        finally:
            if app.poll() is None:
                for sock in runtime.glob("atowm-nested.*/sway-ipc.*.sock"):
                    subprocess.run(["swaymsg", "-s", str(sock), "exit"])
                app.terminate()


def main() -> None:
    if kde:
        command = [
            "kwin_wayland", "--virtual", "--width", "1920", "--height", "1200", "--socket", "host",
            "--no-global-shortcuts", "--no-kactivities", "--no-lockscreen",
        ]
    else:
        command = [
            "gnome-shell", "--wayland", "--headless", "--no-x11", "--wayland-display=host",
            "--virtual-monitor=1920x1200",
        ]
    # The Nix build sandbox has no system bus. Keep all requests on the test bus.
    os.environ["DBUS_SYSTEM_BUS_ADDRESS"] = os.environ["DBUS_SESSION_BUS_ADDRESS"]
    with subprocess.Popen(command) as host:
        try:
            for _ in range(200):
                if (runtime / "host").is_socket() or host.poll() is not None:
                    break
                time.sleep(0.05)
            assert host.poll() is None
            os.environ["WAYLAND_DISPLAY"] = "host"
            time.sleep(1)
            exercise()
        finally:
            host.terminate()


if __name__ == "__main__":
    main()
