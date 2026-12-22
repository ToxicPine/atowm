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
from itertools import pairwise
from pathlib import Path

from gi.repository import Gio, GioUnix, GLib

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
BELL_X = 877  # Centre of the inbox button at the initial 1120px width.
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


def move(session: Session, x: float, y: float, delay: float = 0.1) -> None:
    call(*session, "NotifyPointerMotionRelative", GLib.Variant("(dd)", (x, y)))
    time.sleep(delay)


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
    return float(x), float(y)


def click_bell(session: Session, x: float, y: float) -> None:
    mark = trace.stat().st_size
    move(session, BELL_X - x, 15 - y)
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
    # Ask the inner compositor to include its cursor in a capture. Moving
    # over empty wallpaper must leave the pixels under the pointer unchanged.
    (display,) = (p for p in runtime.glob("atowm-nested.*/wayland-*") if p.is_socket())
    env = {**os.environ, "WAYLAND_DISPLAY": str(display)}
    capture = ["grim", "-c", "-t", "ppm", "-g", f"{int(x) - 8},{int(y) - 8} 64x64", "-"]
    before = subprocess.check_output(capture, env=env)
    move(session, 80, 0)
    assert subprocess.check_output(capture, env=env) == before, "Sway rendered a second cursor"
    click_bell(session, x + 80, y)

    mark = trace.stat().st_size
    move(session, 560 - BELL_X, -30)
    # Sway must tell the focused client when the pointer leaves the desktop.
    expect(r"-> wl_pointer#\d+\.leave\(", mark)
    mark = trace.stat().st_size
    button(session, True)
    expect(r"xdg_toplevel#\d+\.move\(wl_seat#", mark)
    move(session, 60, 40)
    button(session, False)
    # A completed drag leaves the pointer on the same part of the header.
    expect(r"wl_pointer#\d+\.enter\(\d+, wl_surface#\d+, 560\.0+, 15\.0+", mark)
    move(session, 0, 120)
    # A new Home starts empty. Check the workspace transition before
    # separately exercising the terminal shortcut.
    (sock,) = runtime.glob("atowm-nested.*/sway-ipc.*.sock")

    def focused() -> str:
        workspaces = json.loads(subprocess.check_output(["swaymsg", "-s", str(sock), "-rt", "get_workspaces"]))
        return next(w["name"] for w in workspaces if w["focused"])

    previous = focused()
    shortcut(session, SUPER, SHIFT, ord("n"))
    deadline = time.monotonic() + 3
    while focused() == previous:
        if time.monotonic() >= deadline:
            raise AssertionError("New Home shortcut did not switch workspaces")
        time.sleep(0.05)
    terminal = r'set_app_id\("kitty"\)'
    for keys, event in [
        ((SUPER, ALT, ord("n")), '"atowm-create"'),
        ((SUPER, ord("i")), '"atowm-inbox"'),
        ((SUPER, ord("/")), '"atowm-help"'),
        ((SUPER, ALT, ord("y")), '"atowm-controls"'),
        ((SUPER, 0xFF0D), terminal),
        ((SUPER, 0xFF0D), terminal),
        ((SUPER, ALT, ord("d")), '"atowm-apps"'),
        ((SUPER, ALT, ord(" ")), '"atowm-switch"'),
        ((SUPER, ord("r")), '"atowm-history"'),
    ]:
        mark = trace.stat().st_size
        shortcut(session, *keys)
        expect(event, mark)
        if event != terminal:
            shortcut(session, ESCAPE)
        time.sleep(0.3)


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
    destination = f"-> {viewport}.set_destination({size[0]}, {size[1]})"
    # Returning from fullscreen must present a new frame at the old size.
    _, found, frame = events.rpartition(destination)
    if not found:
        return False
    buffer = re.search(
        rf"-> wl_shm_pool#\d+\.create_buffer\(new id (wl_buffer#\d+), 0, {pixels[0]}, {pixels[1]},", frame
    )
    return buffer is not None and f"-> {surface}.attach({buffer[1]}," in frame[buffer.end():]


def check_output(scale: float, width: int = 1120) -> tuple[int, int]:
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
        return size
    raise AssertionError(f"Expected scale {scale}, width={width}, last size {size}")


def check_keymap() -> None:
    # Compare what a real client gets, including variants and options.
    def keymap(server: str) -> bytes:
        return subprocess.check_output(
            ["xkbcli", "dump-keymap-wayland"], env={**os.environ, "WAYLAND_DISPLAY": server}, timeout=3
        )

    (display,) = (p for p in runtime.glob("atowm-nested.*/wayland-*") if p.is_socket())
    assert keymap(str(display)) == keymap("host")


def check_keyboard(session: Session) -> None:
    (sock,) = runtime.glob("atowm-nested.*/sway-ipc.*.sock")
    sway = ["swaymsg", "-s", str(sock)]

    def layout(name: str, index: int) -> None:
        deadline = time.monotonic() + 3
        while True:
            inputs = json.loads(subprocess.check_output([*sway, "-rt", "get_inputs"]))
            (keyboard,) = (device for device in inputs if device["type"] == "keyboard")
            if keyboard["xkb_active_layout_name"] == name and keyboard["xkb_active_layout_index"] == index:
                return
            if time.monotonic() >= deadline:
                raise AssertionError(f"Expected {name} at index {index}, got {keyboard}")
            time.sleep(0.05)

    layout("English (US)", 0)
    check_keymap()
    shortcut(session, SUPER, ord(" "))  # GNOME switches groups in the same keymap.
    layout("German", 1)
    subprocess.run(
        [
            "gsettings", "set", "org.gnome.desktop.input-sources", "sources",
            "[('xkb', 'fr'), ('xkb', 'us+dvorak')]",
        ],
        check=True,
    )
    layout("French", 0)
    check_keymap()
    shortcut(session, SUPER, ord(" "))
    layout("English (Dvorak)", 1)
    subprocess.run([*sway, "input type:keyboard xkb_switch_layout next"], check=True)
    layout("English (Dvorak)", 1)
    subprocess.run([*sway, "reload"], check=True)
    layout("English (Dvorak)", 1)
    check_keymap()
    # The physical L key is N in Dvorak. Exercise Sway's Super+Alt+N binding.
    mark = trace.stat().st_size
    for code in (125, 56, 38, -38, -56, -125):
        call(*session, "NotifyKeyboardKeycode", GLib.Variant("(ub)", (abs(code), code > 0)))
    expect('"atowm-create"', mark)
    shortcut(session, ESCAPE)


def check_live_resize(session: Session, surface: str) -> None:
    # Drag the west edge at 150% with the terminals still open. The shadow
    # surface doubles as the resize handle, so identify it by pointer enter.
    mark = trace.stat().st_size
    move(session, -BELL_X - 4, 200)  # From the inbox button to 4px outside the frame.
    border = expect(r"wl_pointer#\d+\.enter\(\d+, (wl_surface#\d+),", mark)[1]
    button(session, True)
    expect(r"-> xdg_toplevel#\d+\.resize\(wl_seat#\d+, \d+, 4\)", mark)
    start = trace.stat().st_size
    steps = 40
    width = 1120 - steps * 4
    for _ in range(steps):
        move(session, 4, 0, delay=1 / 120)
    check_output(1.5, width)
    end = trace.stat().st_size
    button(session, False)

    # Check progress while the button was held without a machine-specific
    # frame rate threshold. Each repaint should keep its host frame callback.
    drag = trace.read_bytes()[start:end].decode(errors="replace")
    callbacks = list(re.finditer(rf"-> {surface}\.frame\(new id (wl_callback#\d+)\)", drag))
    assert len(callbacks) >= 2
    for current, following in pairwise(callbacks):
        # IDs can be reused, including by clients on the other side of Sway.
        assert f"{{Default Queue}} {current[1]}.done(" in drag[current.end():following.start()]
    assert f"-> {border}.attach(wl_buffer#" not in drag
    expect(rf"-> {border}\.attach\(wl_buffer#", end)
    expect(r"-> wp_cursor_shape_device_v1#\d+\.set_shape\(\d+, 25\)", end)
    # The opposite handle must follow the new width after the shadow returns.
    move(session, width + 8, 0)
    expect(r"-> wp_cursor_shape_device_v1#\d+\.set_shape\(\d+, 18\)", end)
    restored = check_output(1.5, width)

    # Keep both terminals open while changing the outer window at 150%.
    mark = trace.stat().st_size
    shortcut(session, SUPER, SHIFT, ord("f"))
    expect(r"-> xdg_toplevel#\d+\.set_fullscreen\(", mark)
    assert check_output(1.5, 1280) == (1280, 800)
    mark = trace.stat().st_size
    shortcut(session, SUPER, ALT, SHIFT, ord("f"))
    expect(r"-> xdg_toplevel#\d+\.unset_fullscreen\(", mark)
    assert check_output(1.5, width) == restored


@contextmanager
def nested_session(*args: str) -> Iterator[subprocess.Popen[bytes]]:
    entry = GioUnix.DesktopAppInfo.new("atowm-nested.desktop")
    assert entry is not None and entry.should_show()
    assert entry.get_icon().to_string() == "atowm-nested"
    assert entry.get_commandline() == "atowm-nested"
    # An inherited host plugin path must not displace the bundled frame.
    env = {**os.environ, "WAYLAND_DEBUG": "1", "LIBDECOR_PLUGIN_DIR": "/nonexistent"}
    command = [entry.get_executable(), *args]
    with trace.open("wb") as log, subprocess.Popen(command, stderr=log, env=env) as app:
        try:
            expect(r'-> xdg_toplevel#\d+\.set_app_id\("atowm-nested"\)')
            yield app
        finally:
            if app.poll() is None:
                app.terminate()
    assert not list(runtime.glob("atowm-nested.*"))


def toggle_fullscreen() -> None:
    (sock,) = runtime.glob("atowm-nested.*/sway-ipc.*.sock")
    subprocess.run(["swaymsg", "-s", str(sock), "atowm_nested_fullscreen"], check=True)


def exercise() -> None:
    with nested_session() as app:
        check_output(1.0)
        if kde:
            check_keymap()
            set_scale(1.5)
            check_output(1.5)
            kwin("win.frameGeometry = {x: 30, y: 40, width: 993, height: 681};", "resize")
            check_output(1.5, 993)
            # At 120%, truncating 1032 / 1.2f loses one logical column.
            set_scale(1.2)
            kwin("win.frameGeometry = {x: 30, y: 40, width: 860, height: 625};", "fractional")
            restored = check_output(1.2, 860)
            # Start fullscreen from the host, then leave it from Nested.
            kwin("win.fullScreen = true;", "fullscreen")
            assert check_output(1.2, 1600) == (1600, 1000)
            toggle_fullscreen()
            assert check_output(1.2, 860) == restored
            kwin("win.closeWindow();", "close")
        else:
            with gnome_input() as session:
                surface = expect(r"get_viewport\(new id wp_viewport#\d+, (wl_surface#\d+)\)")[1]
                check_input(session, surface)
                set_scale(1.25)
                check_output(1.25)
                enter_content(session, surface, 1.25)
                set_scale(1.5)
                check_output(1.5)
                click_bell(session, *enter_content(session, surface, 1.5))
                check_live_resize(session, surface)
                check_keyboard(session)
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
        events = trace.read_text(errors="replace")
        # Client requests received by Sway are fine. Sway must never send
        # a cursor surface or a hide request to this cursor-shape host.
        assert not re.search(r"-> wl_pointer#\d+\.set_cursor\(", events)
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
                expect(r"-> xdg_surface#\d+\.set_window_geometry\(0, 0, 1120, 700\)")
                toggle_fullscreen()
                assert check_output(1.0, 1920) == (1920, 1200)
                subprocess.run(["swaymsg", "fullscreen disable"], check=True)
                assert check_output(1.0) == (1120, 700)
                (sock,) = runtime.glob("atowm-nested.*/sway-ipc.*.sock")
                sway_pid = int(sock.stem.split(".")[-1])
                app.terminate()
                assert app.wait(timeout=5) == 128 + signal.SIGTERM
                assert not Path(f"/proc/{sway_pid}").exists()
            subprocess.run(["swaymsg", "-t", "get_version"], check=True)
        finally:
            host.terminate()


def main() -> None:
    if sys.argv[1] == "sway":
        check_sway_host()
        return
    if kde:
        # KWin supplies a keyboard at startup, before any input is injected.
        config = Path.home() / ".config"
        config.mkdir(exist_ok=True)
        (config / "kxkbrc").write_text(
            "[Layout]\nUse=true\nLayoutList=gb,us\nVariantList=,dvorak\nOptions=caps:escape\n"
        )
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
                with nested_session("--fullscreen") as app:
                    assert check_output(1.2, 1600) == (1600, 1000)
                    # With no prior window, KWin leaves the restored size to Nested.
                    mark = trace.stat().st_size
                    toggle_fullscreen()
                    toplevel = expect(r"-> (xdg_toplevel#\d+)\.unset_fullscreen\(", mark)[1]
                    expect(rf"{toplevel}\.configure\(0, 0,", mark)
                    assert check_output(1.2) == (1120, 700)
                    host.kill()
                    host.wait(timeout=5)
                    assert app.wait(timeout=5) == 1
        finally:
            host.terminate()


if __name__ == "__main__":
    main()
