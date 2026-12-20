"""Run real host window-management operations on a throwaway virtual monitor."""

import json
import math
import os
import re
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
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


Session = tuple[str, str, str]
SUPER, ALT, SHIFT, ESCAPE = 0xFFEB, 0xFFE9, 0xFFE1, 0xFF1B


@contextmanager
def gnome_input() -> Iterator[Session]:
    # Inject into the host so these tests catch shortcuts swallowed by GNOME.
    name = "org.gnome.Mutter.RemoteDesktop"
    (path,) = call(name, "/org/gnome/Mutter/RemoteDesktop", name, "CreateSession")
    assert isinstance(path, str)
    session = (name, path, name + ".Session")
    call(*session, "Start")
    try:
        yield session
    finally:
        call(*session, "Stop")


def shortcut(session: Session, *keys: int) -> None:
    for symbol in (*keys, *(-key for key in reversed(keys))):
        args = GLib.Variant("(ub)", (abs(symbol), symbol > 0))
        call(*session, "NotifyKeyboardKeysym", args)
        time.sleep(0.05)


def move(session: Session, x: float, y: float) -> None:
    call(*session, "NotifyPointerMotionRelative", GLib.Variant("(dd)", (x, y)))
    time.sleep(0.1)


def button(session: Session, pressed: bool) -> None:
    call(*session, "NotifyPointerButton", GLib.Variant("(ib)", (272, pressed)))
    time.sleep(0.08)


def expect(pattern: str, start: int = 0) -> re.Match[str]:
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        with trace.open(errors="replace") as log:
            log.seek(start)
            if match := re.search(pattern, log.read()):
                return match
        time.sleep(0.05)
    raise AssertionError(f"Missing Wayland event {pattern}")


def enter_content(session: Session, surface: str, scale: float) -> tuple[float, float]:
    # Cross the window boundary so the host issues a fresh enter serial.
    # Use the left edge to avoid GNOME's overview hot corner.
    move(session, -2000, 0)
    mark = trace.stat().st_size
    move(session, 960 / scale, 0)
    point = expect(rf"wl_pointer#\d+\.enter\((\d+), {surface}, ([\d.]+), ([\d.]+)", mark)
    serial, x, y = point.groups()
    expect(rf"-> wp_cursor_shape_device_v1#\d+\.set_shape\({serial}, 1\)", mark)
    print(f"Host default cursor at {scale:g}x")
    return float(x), float(y)


def click_bell(session: Session, x: float, y: float) -> None:
    mark = trace.stat().st_size
    move(session, 910 - x, 15 - y)
    button(session, True)
    button(session, False)
    expect('"atowm-inbox"', mark)
    # Mutter creates the keyboard on first use. Wait for the overlay to
    # receive focus before sending the first meaningful key.
    shortcut(session, SHIFT)
    expect(r"wl_keyboard#\d+\.enter", mark)
    shortcut(session, ESCAPE)
    time.sleep(0.3)


def check_input(session: Session, surface: str) -> None:
    # Mutter chooses the vertical placement. Derive it from the actual enter.
    move(session, -2000, -2000)
    move(session, 0, 600)
    x, y = enter_content(session, surface, 1.0)
    # The host supplies the west resize cursor at the left frame edge.
    mark = trace.stat().st_size
    move(session, -x - 4, 0)
    expect(r"-> wp_cursor_shape_device_v1#\d+\.set_shape\(\d+, 25\)", mark)
    move(session, x + 4, 0)
    # Cross an empty area. Cursor movement should not require a new desktop
    # buffer on every event, even if the clock happens to tick during the test.
    mark = trace.stat().st_size
    for dx in (15, -15) * 3:
        move(session, dx, 0)
    with trace.open(errors="replace") as log:
        log.seek(mark)
        redraws = log.read().count(f"{surface}.attach(")
    assert redraws < 4, redraws
    print(f"Six pointer moves, {redraws} content buffer submissions")
    click_bell(session, x, y)

    mark = trace.stat().st_size
    move(session, -350, -30)
    # Only the inner server sends a leave in this process. The host
    # sends its own leave to both wlroots and the decoration plugin.
    expect(r"-> wl_pointer#\d+\.leave\(", mark)
    mark = trace.stat().st_size
    button(session, True)
    expect(r"xdg_toplevel#\d+\.move\(wl_seat#", mark)
    move(session, 60, 40)
    button(session, False)
    # A completed drag leaves the pointer on the same part of the header.
    expect(r"wl_pointer#\d+\.enter\(\d+, wl_surface#\d+, 560\.0+, 15\.0+", mark)
    move(session, 0, 120)
    terminal = r'set_app_id\("kitty"\)'
    for keys, event in [
        ((SUPER, ALT, ord("n")), '"atowm-create"'),
        ((SUPER, ord("i")), '"atowm-inbox"'),
        ((SUPER, ord("/")), '"atowm-help"'),
        ((SUPER, SHIFT, ord("n")), terminal),
        ((SUPER, 0xFF0D), terminal),
        ((SUPER, ALT, ord("d")), '"menu"'),
        ((SUPER, ord("j")), '"atowm-switch"'),
        ((SUPER, ord("r")), '"atowm-history"'),
    ]:
        mark = trace.stat().st_size
        shortcut(session, *keys)
        expect(event, mark)
        if event != terminal:
            shortcut(session, ESCAPE)
        time.sleep(0.3)
    print("Host drag, bell, workspace, inbox, help, terminal, apps, switcher and history passed")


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
    _, found, frame = events.rpartition(destination)
    if not found:
        return False
    # Commit the new viewport before waiting for the first full-size buffer.
    _, committed, frame = frame.partition(f"{surface}.commit()")
    if not committed:
        return False
    buffer = re.search(rf"(?s)create_buffer\(new id (wl_buffer#\d+), 0, {pixels[0]}, {pixels[1]},", frame)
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
        if not math.isclose(output["scale"], scale, abs_tol=1e-6) or size[0] != width:
            continue
        pixels = (math.ceil(size[0] * scale), math.ceil(size[1] * scale))
        assert pixels == (mode["width"], mode["height"])
        if not presented(size, pixels):
            continue
        print(f"Host scale {scale}, logical size {size}, buffer pixels {pixels}")
        return
    raise AssertionError(f"Expected scale {scale}, width={width}, last size {size}")


@contextmanager
def nested_session() -> Iterator[subprocess.Popen[bytes]]:
    # An inherited host plugin path must not displace the bundled frame.
    env = {**os.environ, "WAYLAND_DEBUG": "1", "LIBDECOR_PLUGIN_DIR": "/nonexistent"}
    with trace.open("wb") as log, subprocess.Popen(["atowm-nested"], stderr=log, env=env) as app:
        try:
            yield app
        finally:
            if app.poll() is None:
                app.terminate()


def exercise() -> None:
    with nested_session() as app:
        check_output(1.0)
        surface = expect(r"get_viewport\(new id wp_viewport#\d+, (wl_surface#\d+)\)")[1]
        if kde:
            for scale in (1.25, 1.5):
                set_scale(scale)
                check_output(scale)
            kwin("win.frameGeometry = {x: 30, y: 40, width: 993, height: 681};", "resize")
            check_output(1.5, 993)
            # At 120%, truncating 1032 / 1.2f loses one logical column.
            set_scale(1.2)
            kwin("win.frameGeometry = {x: 30, y: 40, width: 860, height: 625};", "fractional")
            check_output(1.2, 860)
            kwin("win.closeWindow();", "close")
        else:
            with gnome_input() as session:
                check_input(session, surface)
                for scale in (1.25, 1.5):
                    set_scale(scale)
                    check_output(scale)
                    x, y = enter_content(session, surface, scale)
                click_bell(session, x, y)
                shortcut(session, SUPER, 0xFF52)  # Super+Up
                check_output(1.5, 1280)
                # Remove the pointing device over the header, then change
                # scale. A stale decoration pointer used to crash here.
                move(session, -2000, -2000)
                move(session, 350, 15)
            set_scale(1.25)
            check_output(1.25, 1536)
            with gnome_input() as session:
                shortcut(session, ALT, 0xFFC1)  # Alt+F4
        assert app.wait(timeout=5) == 0
        assert not list(runtime.glob("atowm-nested.*"))
        events = trace.read_text(errors="replace")
        # Check the host connection before any nested clients start.
        startup, title, _ = events.partition('set_title("atowm")')
        assert title and re.search(r'\.bind\(\d+, "wp_cursor_shape_manager_v1", 1,', startup)
        assert re.search(r"xdg_toplevel#\d+\.close\(", events)
        # Client requests received by Sway are fine. Sway must never send
        # a cursor surface or a hide request to this cursor-shape host.
        assert not re.search(r"-> wl_pointer#\d+\.set_cursor\(", events)
        if kde:
            assert re.search(r"zxdg_toplevel_decoration_v1#\d+\.configure\(1\)", events)
        assert "set_window_geometry(0, -30," in events


def check_sway_host() -> None:
    # Start with real host IPC and Wayland sockets in the inherited runtime.
    config = Path("sway.conf").resolve()
    config.write_text(
        "output * mode 1920x1200\n"
        'for_window [app_id="atowm-nested"] floating enable, border none\n'
    )
    env = {**os.environ, "WLR_BACKENDS": "headless", "WLR_RENDERER": "pixman"}
    with subprocess.Popen(["sway", "-c", str(config)], env=env) as host:
        try:
            for _ in range(100):
                if list(runtime.glob("sway-ipc.*.sock")) or host.poll() is not None:
                    break
                time.sleep(0.05)
            (outer,) = runtime.glob("sway-ipc.*.sock")
            os.environ.update(SWAYSOCK=str(outer), WAYLAND_DISPLAY="wayland-1")
            with nested_session() as app:
                check_output(1.0)
                # Sway chooses server-side decorations despite the request.
                expect(r"zxdg_toplevel_decoration_v1#\d+\.configure\(2\)")
                expect(r"-> xdg_surface#\d+\.set_window_geometry\(0, 0, 1120, 700\)")
                (sock,) = runtime.glob("atowm-nested.*/sway-ipc.*.sock")
                sway_pid = int(sock.stem.split(".")[-1])
                app.terminate()
                assert app.wait(timeout=5) == 128 + signal.SIGTERM
                assert not Path(f"/proc/{sway_pid}").exists()
                assert not list(runtime.glob("atowm-nested.*"))
                expect(r"-> xdg_toplevel#\d+\.destroy\(")
            subprocess.run(["swaymsg", "-t", "get_version"], check=True)
            print("Launcher SIGTERM stopped only nested Sway and cleaned up")
        finally:
            host.terminate()


def main() -> None:
    if sys.argv[1] == "sway":
        check_sway_host()
        return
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
            if kde:
                # A lost host must take down Sway and its private runtime.
                os.environ["WAYLAND_DISPLAY"] = str(runtime / "host")
                with nested_session() as app:
                    check_output(1.2)
                    host.kill()
                    host.wait(timeout=5)
                    assert app.wait(timeout=5) == 1
                    assert not list(runtime.glob("atowm-nested.*"))
                    print("Host disconnect cleaned up the nested session")
        finally:
            host.terminate()


if __name__ == "__main__":
    main()
