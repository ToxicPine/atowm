"""A headless Sway session with the GTK shell and native Wayland clients."""

import concurrent.futures
import gc
import json
import os
import shlex
import socket
import subprocess
import time
import weakref
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from functools import partial
from itertools import batched, pairwise
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import ANY, Mock, patch

import cairo
from atowm.clipboard.dialog import ClipboardDialog
from atowm.clipboard.history import Policy as ClipboardPolicy
from atowm.environment import Environment
from atowm.integrations.waterfall import NAME, PATH
from atowm.keybindings import DEFAULTS, Keybindings
from atowm.model import Catalogue, Launch, Task, Timer, terminal_command, uid
from atowm.notifications.feed import Notice, Policy
from atowm.notifications.inbox import Inbox
from atowm.projects import Project
from atowm.reading import Absent, Checking, Failed, Ready
from atowm.session import sway
from atowm.session.events import DesktopEvents
from atowm.session.launcher import Launcher
from atowm.session.menu import SessionMenu
from atowm.session.panes import Pane, Tab, panes
from atowm.session.shell import Shell
from atowm.session.ssh import Connection, Connections, login
from atowm.settings import Settings
from atowm.status import audio as sound
from atowm.status import battery, dbus, displays, power, radios
from atowm.status import network as links
from atowm.status.capture import Sink, Source
from atowm.status.controls import Controls, tile_row_sizes
from atowm.status.device import Level
from atowm.status.item import Status, StatusItem
from atowm.status.login import Action
from atowm.status.radios import Radio, RadioState
from atowm.status.topbar import BarOptions, TopBar
from atowm.theme import COLORS, NOTICE, chrome, load_theme
from atowm.ui import glyphs
from atowm.ui.bindings import Gdk, GdkPixbuf, Gio, GLib, Gtk, Layer, Pango
from atowm.ui.overlay import Overlay
from atowm.ui.widgets import Wheel
from atowm.workspaces import rail
from atowm.workspaces.activity import Branch, Device, RemoteLocation, StatusIcon, WorkspaceRow
from atowm.workspaces.create import Create
from atowm.workspaces.guide_surface import GuideSurface, application_icon
from atowm.workspaces.history import ConfirmClose, History
from atowm.workspaces.recovery import Recovery
from atowm.workspaces.switcher import Switcher
from atowm_common import icons
from atowm_common.events import Reader, event_path
from atowm_common.projects import DirectoryError, DirectoryIssue
from atowm_remote.server import catalogue as remote_catalogue
from atowm_viewer import Target
from atowm_viewer.client import Rejected, RemoteApp, RemoteMenu, RemoteSession, RequestError, Scan
from desktop import check_dividers, input_devices, keys, pump

from atowm import integrations


@contextmanager
def held_modifier(modifier: str, *stroke: str) -> Iterator[None]:
    # wtype waits at "-" for stdin. Release only after GTK has shown the hints.
    args = ["wtype", "-M", modifier, "-", *stroke, "-m", modifier]
    with subprocess.Popen(args, stdin=subprocess.PIPE) as keyboard:
        yield
        assert keyboard.stdin
        keyboard.stdin.close()
        pump(lambda: keyboard.poll() is not None, f"{modifier} release timed out")
        assert keyboard.returncode == 0


def send_key(window: Gtk.Window, key: int, *, presses: int = 1) -> None:
    # Use a real keymap for GTK's editing bindings. Repeated presses share one release.
    with input_devices():
        display = window.get_display()
        keymap = Gdk.Keymap.get_for_display(display)
        pump(
            lambda: display.get_default_seat().get_keyboard() and keymap.get_entries_for_keyval(key)[0],
            "Missing keyboard mapping",
        )
        event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        keyboard = display.get_default_seat().get_keyboard()
        surface = window.get_window()
        assert keyboard and surface
        event.key.window = surface
        event.set_device(keyboard)
        event.key.keyval = key
        event.key.hardware_keycode = keymap.get_entries_for_keyval(key)[1][0].keycode
        for _ in range(presses):
            window.emit("key-press-event", event)
        event.type = Gdk.EventType.KEY_RELEASE
        window.emit("key-release-event", event)


def exercise_clipboard() -> None:
    history = shell.clipboard
    assert history and not history.items
    shortcut = ("-M", "logo", "-M", "shift", "-k", "v", "-m", "shift", "-m", "logo")

    def copy(data: bytes, mime: str = "text/plain") -> None:
        subprocess.run(["wl-copy", "--type", mime], input=data, check=True)
        pump(lambda: history.items and history.items[0].data == data, "Missing clipboard offer")

    def open_dialog() -> ClipboardDialog:
        keys(*shortcut)
        pump(lambda: isinstance(shell.prompt, ClipboardDialog), "Clipboard did not open")
        assert isinstance(shell.prompt, ClipboardDialog)
        return shell.prompt

    subprocess.run(["wl-copy", "--sensitive"], input=b"private", check=True)
    subprocess.run(["wl-copy", "--primary"], input=b"selection", check=True)
    copy(b"I'll bring the USB-C adapter. Can you grab the spare display cable?")
    assert len(history.items) == 1
    png = (Path(chrome.__file__).parent / "art" / "meridian.png").read_bytes()
    # The thumbnail should outlive its decoder without waiting for cyclic GC.
    loader = GdkPixbuf.PixbufLoader.new_with_type("png")
    decoder = weakref.ref(loader)
    with patch.object(GdkPixbuf.PixbufLoader, "new_with_type", lambda _, source=loader: source):
        copy(png, "image/png")
    del loader
    assert decoder() is None
    assert history.items[0].thumbnail and history.items[0].thumbnail.get_height() <= 112
    code = b'output "DP-1" {\n    mode 3840x2160\n    scale 1.5\n    position 1536 0\n}\n'
    copy(code)
    copy(b"https://github.com/ToxicPine/atowm/pull/48")
    dialog = open_dialog()
    assert dialog.chosen and not dialog.chosen.preview
    keys("-M", "ctrl", "-k", "Down", "-m", "ctrl")
    assert dialog.index == 0 and dialog.window.get_focus() == dialog.entry
    keys("-k", "Down")
    assert dialog.chosen and dialog.chosen.clip.data == code
    assert dialog.chosen.title.get_text() == 'output "DP-1" {'
    pump(dialog.chosen.reveal.get_child_revealed, "Clipboard preview did not expand")
    code_row = dialog.chosen
    keys("-k", "Up")
    assert code_row.title.get_text() == 'output "DP-1" { …'
    keys("-k", "Down")
    pump(code_row.reveal.get_child_revealed, "Clipboard preview did not reopen")
    assert dialog.body.get_allocated_width() == 720
    detail = dialog.chosen.reveal.get_child()
    assert isinstance(detail, Gtk.Box)
    assert detail.get_children()[0].get_allocated_height() == 4 * 22
    keys("-k", "Tab", "-k", "Tab", "-k", "Return")
    assert dialog.chosen.clip.pinned
    with held_modifier("ctrl"):
        pump(lambda: "Ctrl+P" in dialog.hints.get_text(), "Pin shortcut stayed hidden")
        assert "Unpin" in dialog.hints.get_text() and "Scroll" in dialog.hints.get_text()
    pump(lambda: "Ctrl+" not in dialog.hints.get_text(), "Clipboard kept Ctrl hints")
    copy(b"new arrival")
    assert dialog.chosen.clip.data == code
    keys("scale 1.5")
    assert len(dialog.matches) == 1 and dialog.chosen.clip.data == code
    keys("-k", "Return")
    pump(lambda: shell.prompt is None, "Restore did not close history")
    assert subprocess.check_output(["wl-paste", "-n"]) == code
    pump(lambda: history.items[0].data == code, "Restored entry did not move to the top")
    assert len(history.items) == 5 and history.items[0].pinned
    dialog = open_dialog()
    keys("image", "-k", "Return")
    pump(lambda: shell.prompt is None, "Image restore did not close history")
    assert subprocess.check_output(["wl-paste", "-n", "-t", "image/png"]) == png
    pump(lambda: history.items[0].data == png, "Restored image was not observed")
    dialog = open_dialog()
    # Holding Delete clears the query, then stops before it can remove a clip.
    saved = len(history.items)
    dialog.entry.set_text("ee")
    dialog.entry.set_position(0)
    send_key(dialog.window, Gdk.KEY_Delete, presses=3)
    assert not dialog.entry.get_text() and dialog.chosen and len(history.items) == saved
    send_key(dialog.window, Gdk.KEY_Delete)
    assert len(history.items) == saved - 1 and all(clip.data != png for clip in history.items)
    pause = ("-M", "ctrl", "-M", "shift", "-k", "p", "-m", "shift", "-m", "ctrl")
    keys(*pause)
    assert history.paused
    subprocess.run(["wl-copy"], input=b"not retained", check=True)
    keys(*pause)
    copy(b"after pause")
    assert all(clip.data != b"not retained" for clip in history.items)
    clear = ("-M", "ctrl", "-M", "shift", "-k", "Delete", "-m", "shift", "-m", "ctrl")
    keys("after", "-k", "Tab", *clear)
    assert dialog.review.get_mapped() and dialog.window.get_focus() == dialog.cancel
    assert dialog.body.get_allocated_width() == 480
    copy(b"while reviewing")
    keys("-k", "Return")
    assert history.items and dialog.entry.get_text() == "after" and dialog.chosen
    assert dialog.window.get_focus() == dialog.chosen.restore
    keys(*clear, "-k", "Right", "-k", "Escape")
    assert history.items and not dialog.review.get_visible()
    keys(*clear, "-k", "Tab", "-k", "Return")
    assert not history.items and not dialog.matches and not dialog.chosen
    assert dialog.window.get_focus() == dialog.entry and dialog.body.get_allocated_width() == 720
    assert subprocess.check_output(["wl-paste", "-n"]) == b"while reviewing"
    keys(*shortcut)
    pump(lambda: shell.prompt is None, "Clipboard shortcut did not toggle")
    # Scrolling a preview must leave both the selected clip and search focus intact.
    long_line = b"x" * 5000 + b" unabridged"
    copy(long_line)
    copy(b"Header\n" + b"\n".join(f"Line {i}".encode() for i in range(20)))
    dialog = open_dialog()
    assert dialog.chosen and dialog.chosen.preview
    view = dialog.chosen.preview.get_vadjustment()
    assert view.get_value() == 0 and view.get_page_size() == 4 * 22

    def scroll(key: str) -> None:
        keys("-M", "ctrl", "-k", key, "-m", "ctrl")
        assert dialog.window.get_focus() == dialog.entry

    scroll("Down")
    assert view.get_value() == 22
    scroll("Page_Down")
    assert view.get_value() == 22 + view.get_page_size()
    scroll("Page_Up")
    scroll("Up")
    assert view.get_value() == 0 and dialog.index == 0
    keys("-k", "Down")
    assert dialog.chosen.clip.data == long_line and dialog.chosen.preview
    pump(dialog.chosen.reveal.get_child_revealed, "Long single line did not expand")
    view = dialog.chosen.preview.get_vadjustment()
    assert view.get_upper() > view.get_page_size() and view.get_value() == 0
    scroll("End")
    assert view.get_value() == view.get_upper() - view.get_page_size()
    body = dialog.chosen.preview.get_child()
    assert isinstance(body, Gtk.TextView)
    buffer = body.get_buffer()
    assert buffer.get_text(*buffer.get_bounds(), False).endswith("unabridged")
    # Park the row during filtering without keeping a TextView for every hit.
    long_row = dialog.chosen
    end = view.get_value()
    dialog.entry.set_text("Header")
    pump(lambda: long_row.preview is None, "Filtered preview kept its text layout")
    dialog.entry.set_text("")
    keys("-k", "Down")
    pump(long_row.reveal.get_child_revealed, "Long preview did not reopen")
    assert dialog.chosen is long_row and long_row.preview
    view = long_row.preview.get_vadjustment()
    assert view.get_value() == end
    scroll("Home")
    assert view.get_value() == 0 and dialog.chosen.clip.data == long_line
    keys("-k", "Return")
    pump(lambda: shell.prompt is None, "Long text restore did not close history")
    assert subprocess.check_output(["wl-paste", "-n"]) == long_line
    pump(lambda: history.items[0].data == long_line, "Missing restored long line")
    copy(png, "image/png")
    for i in range(4):
        copy(f"Recent {i}".encode())

    # A 720p display at 1.75× has 411 logical pixels. Refitting a full
    # list must leave room for the selected preview and its action strip.
    monitor = shell.window.get_display().get_monitor(0)
    assert monitor
    original = monitor.get_geometry()
    try:
        sway.command("output HEADLESS-1 mode 1280x720 scale 1.75")
        pump(lambda: monitor.get_geometry().height == 411, "Output did not shrink")
        dialog = open_dialog()
        dialog.rows.fit(dialog.limit)
        assert dialog.scroll.get_max_content_height() == dialog.limit

        def visible() -> bool:
            row = dialog.rows.get_selected_row()
            if not row or not dialog.chosen or not dialog.chosen.reveal.get_child_revealed():
                return False
            rect = row.get_allocation()
            page = dialog.scroll.get_vadjustment()
            start = rect.y - page.get_value()
            return start >= 0 and start + rect.height <= page.get_page_size()

        dialog.select(4)
        pump(visible, "Image preview clipped the clipboard actions")
        check_centered(dialog)
        assert dialog.chosen and dialog.chosen.clip.data == png
        assert 1 < dialog.chosen.image.get_allocated_height() < 112
        offset = dialog.chosen.image.translate_coordinates(dialog.chosen.title, 0, 0)
        assert offset and offset[0] == 0, "Image preview must align with the headline"
        scroll("Down")
        assert dialog.index == 4
        keys("-k", "Down")
        pump(visible, "Long text clipped the clipboard actions")
        assert dialog.chosen.clip.data == long_line and dialog.chosen.preview
        sway.command("output HEADLESS-1 mode 800x600 scale 1.5")
        pump(lambda: dialog.body.get_allocated_width() == 501, "Clipboard kept its old width")
        across = dialog.chosen.preview.get_hadjustment()
        assert across.get_upper() == across.get_page_size()
        view = dialog.chosen.preview.get_vadjustment()
        scroll("End")
        assert view.get_value() > 0 and view.get_value() + view.get_page_size() == view.get_upper()
        assert dialog.index == 5 and visible()
        keys("-k", "Escape")
        pump(lambda: shell.prompt is None, "Small clipboard did not close")
    finally:
        sway.command(f"output HEADLESS-1 mode {original.width}x{original.height} scale 1")
        pump(lambda: monitor.get_geometry().height == original.height, "Output did not recover")
    history.clear()
    print("Clipboard text, image, scrolling, filtering, pinning, restore, pause and clear passed")


def exercise_network() -> None:
    (bar,) = shell.bars.views.values()
    network = bar.network
    v4, v6 = socket.AF_INET, socket.AF_INET6
    interfaces = {
        "lo": {v4: [{"addr": "127.0.0.1"}], v6: [{"addr": "::1"}]},
        "bridge": {v4: [{"addr": "172.17.0.1"}]},
        "lan": {v4: [{"addr": "192.168.1.23"}], v6: [{"addr": "fe80::1%lan"}]},
    }
    default = {v4: ("192.168.1.1", "lan")}
    with (
        patch.object(links.netifaces, "interfaces", side_effect=interfaces.keys),
        patch.object(links.netifaces, "gateways", return_value={"default": default}),
        patch.object(links.netifaces, "ifaddresses", side_effect=interfaces.__getitem__),
    ):
        network.display(*links.connection())
        assert network.name.get_tooltip_text() == "lan · 192.168.1.23"
        default.clear()
        del interfaces["bridge"]
        assert links.local_interface() == ("192.168.1.23", "lan")
        del interfaces["lan"][v4]
        network.display(*links.connection())
        assert network.name.get_text() == "Offline"
        address = "2001:db8:1234:5678:9abc:def0:1111:2222"
        interfaces["lan"][v6].append({"addr": address})
        network.display(*links.connection())
        assert network.name.get_tooltip_text() == f"lan · {address}"
    assert network.get_children() == [network.signal, network.name]
    with patch.object(links, "local_interface", return_value=("10.0.0.1", "wlan0")):
        ssid = "Studio · West Wing Laboratory"
        props = {"Ssid": GLib.Variant("ay", list(ssid.encode())), "Strength": GLib.Variant("y", 68)}
        replies = [
            GLib.Variant("(o)", ("/device",)),
            GLib.Variant("(v)", (GLib.Variant("o", "/access_point"),)),
            GLib.Variant("(a{sv})", (props,)),
        ]
        with patch.object(links, "read", side_effect=replies):
            network.display(*links.connection())
        assert network.name.get_text() == ssid and network.name.get_max_width_chars() == 26
        assert network.signal.get_visible() and network.signal.glyph is glyphs.SIGNAL[3]
        assert network.name.get_tooltip_text() == f"{ssid} · 68%\nwlan0 · 10.0.0.1"
        with (
            patch.object(links, "read", side_effect=GLib.Error("No service")),
            patch.object(
                subprocess, "check_output", return_value=b"\tSSID: Caf\\xc3\\xa9\n\tsignal: -62 dBm\n"
            ),
        ):
            assert links.connection()[0] == links.Link("Café", 76)
    modem = {
        "Ports": GLib.Variant("a(su)", [("wwan0", 2)]),
        "AccessTechnologies": GLib.Variant("u", (1 << 15) | (1 << 14)),
        "SignalQuality": GLib.Variant("(ub)", (40, True)),
        "Bearers": GLib.Variant("ao", ["/bearer"]),
    }
    objects = {
        "/modem": {links.MM + ".Modem": modem},
        "/bearer": {links.MM + ".Bearer": {"Interface": GLib.Variant("s", "ppp0")}},
    }
    with patch.object(links, "read", return_value=GLib.Variant("(a{oa{sa{sv}}})", (objects,))):
        assert links.cellular("wwan1") is None
        assert links.cellular("ppp0") == links.Link("5G", 40)
        with patch.object(links, "local_interface", return_value=("10.0.0.2", "wwan0")):
            network.display(*links.connection())
        assert network.name.get_text() == "5G" and network.signal.glyph is glyphs.SIGNAL[2]
    modem["SignalQuality"] = GLib.Variant("(ub)", (40, False))
    modem["AccessTechnologies"] = GLib.Variant("u", 1 << 14)
    with patch.object(links, "read", return_value=GLib.Variant("(a{oa{sa{sv}}})", (objects,))):
        assert links.cellular("wwan0") == links.Link("4G")
    network.display(links.Link("4G"), "wwan0", "10.0.0.2")
    assert not network.signal.get_visible()
    with patch.object(links, "local_interface", return_value=("10.0.0.2", "enp2s0")):
        network.display(*links.connection())
    assert network.name.get_text() == "Ethernet" and not network.signal.get_visible()
    network.display(*links.connection())
    print("Network tooltip, offline, IPv6, Ethernet, Wi-Fi and modem strengths passed")


def exercise_capture_controls() -> None:
    bars = shell.bars
    state: dict[Source, bool | None] = {Source.MIC: True, Source.CAMERA: True}
    changes: list[tuple[Source, bool]] = []

    def device_state(source: Source, target: bool | None) -> bool | None:
        if target is not None:
            changes.append((source, target))
            state[source] = target
        return state[source]

    for source, action, key in ((Source.MIC, "Unmute", "m"), (Source.CAMERA, "Enable", "v")):
        control = shell.system.controls[source]
        with patch.object(control, "operation", partial(device_state, source)):
            control.refresh()
            pump(lambda: control.enabled is True, "Device did not become available")
            first, second = [bar.lamps[source] for bar in bars.views.values()]
            assert first.button and second.button
            shell.system.capture.publish(Ready(frozenset([source])))
            # Queue a read without pumping GTK. Its late result must not
            # overwrite the click or clear the busy state on either output.
            control.refresh()
            assert control.running
            first.button.clicked()
            assert not second.button.get_sensitive()
            assert "Super+" not in (second.button.get_tooltip_text() or "")
            second.button.clicked()
            pump(lambda: first.off and second.off, "Outputs disagree after click")
            assert first.active and second.active
            assert changes == [(source, False)]
            tooltip = second.button.get_tooltip_text() or ""
            assert tooltip.startswith(action) and f"Super+{key.upper()}" in tooltip
            second.button.clicked()
            pump(lambda: not first.off and not second.off, "Second output could not toggle back")
            assert changes == [(source, False), (source, True)]
            changes.clear()
            keys("-M", "logo", "-k", key, "-m", "logo")
            pump(lambda: first.off and second.off, "Shortcut did not disable the device")
            keys("-M", "logo", "-k", key, "-m", "logo")
            pump(lambda: not first.off and not second.off, "Shortcut did not restore the device")
            assert changes == [(source, False), (source, True)]
            changes.clear()
            # The system may accept a write without applying it. Report the
            # confirmed state once, even with two outputs and a second click.
            with (
                patch.object(control, "operation", return_value=True),
                patch.object(shell.notifications, "error") as report,
            ):
                first.button.clicked()
                second.button.clicked()
                pump(lambda: control.ready, "Rejected toggle did not unlock")
                report.assert_called_once()
                assert source.lower() in report.call_args.args[0]
                assert not first.off and not second.off
            state[source] = False
            control.refresh()
            pump(lambda: first.off and second.off, "External device change missed")
            state[source] = None
            control.refresh()
            pump(lambda: control.enabled is None, "Device removal missed")
            assert not first.button.get_sensitive() and not second.button.get_sensitive()
            assert "Super+" not in (first.button.get_tooltip_text() or "")
            assert not first.off and not second.off
            for button in (first.button, second.button):
                assert button.get_style_context().has_class("live")
            shell.system.capture.publish(Failed("PipeWire unavailable"))
            assert not first.button.get_style_context().has_class("live")
    print("Microphone and camera actions, external changes and cross-output state passed")


def exercise_session_menu() -> None:
    shortcut = ("-M", "logo", "-M", "shift", "-k", "e", "-m", "shift", "-m", "logo")
    session = shell.system.session
    caps = session.capabilities
    suspend = caps[Action.SUSPEND]
    restart = caps[Action.REBOOT]
    poweroff = caps[Action.POWER_OFF]

    def open_menu() -> SessionMenu:
        keys(*shortcut)
        pump(lambda: isinstance(shell.prompt, SessionMenu), "Session menu did not open")
        assert isinstance(shell.prompt, SessionMenu)
        return shell.prompt

    with patch("atowm.status.login.perform") as perform:
        # Like the radios, logind updates the session while the picker is closed.
        # A burst should cause one read per capability and opening should add none.
        with (
            patch.object(suspend, "read", return_value="yes") as can_suspend,
            patch.object(restart, "read", return_value="yes") as can_reboot,
            patch.object(poweroff, "read", return_value="yes") as can_power_off,
        ):
            for _ in range(10):
                shell.system.properties("org.freedesktop.login1.Manager", {"BlockInhibited"})
            pump(
                lambda: all(device.current == Ready("yes") for device in caps.values()),
                "Missed logind updates with the session menu closed",
            )
            assert shell.prompt is None
            menu = open_menu()
            for read in (can_suspend, can_reboot, can_power_off):
                read.assert_called_once_with()
            assert not any(device.refresh in shell.system.pending for device in caps.values())
        assert menu.rows.get_selected_row() == menu.rows.get_row_at_index(0)
        assert menu.body.get_allocated_width() == 480
        assert not any(number.get_visible() for number in menu.numbers.values())
        with held_modifier("alt", "-k", "2"):
            pump(lambda: all(n.get_visible() for n in menu.numbers.values()), "Alt did not reveal numbers")
            assert "Alt+1" in menu.hints.get_text()
        pump(lambda: not any(n.get_visible() for n in menu.numbers.values()), "Numbers survived release")
        assert menu.rows.get_selected_row() == menu.rows.get_row_at_index(1)
        keys("-k", "Tab")
        assert menu.window.get_focus() == menu.close and "Close" in menu.hints.get_text()
        keys("-k", "Tab", "-k", "KP_3", "-k", "Return", "-k", "Right")
        assert menu.pending == Action.REBOOT and menu.window.get_focus() == menu.confirm
        assert menu.body.get_allocated_width() == 480
        keys("-M", "ctrl", "-k", "Return", "-m", "ctrl")
        assert menu.pending == Action.REBOOT and not menu.closing
        perform.assert_not_called()
        # A late capability failure must not redirect confirmation to Suspend.
        restart.publish(Failed("Service unavailable"))
        assert menu.pending is None and menu.rows.get_selected_row() is None
        keys("-k", "Return")
        perform.assert_not_called()
        restart.publish(Ready("yes"))
        assert menu.rows.get_selected_row() is None and "Enter" not in menu.hints.get_text()
        for digit in ("0", "5", "KP_9"):
            keys("-k", "1", "-k", digit, "-k", "Return")
            assert menu.rows.get_selected_row() is None and not menu.closing
        keys("-k", "2")
        with (
            patch.object(suspend, "read", return_value=None),
            patch.object(restart, "read", return_value="yes"),
            patch.object(poweroff, "read", return_value="challenge"),
        ):
            shell.system.signal("org.freedesktop.login1.Manager", "SessionNew", GLib.Variant("()", ()))
            pump(lambda: suspend.current == Absent("Not supported"), "Missed logind session change")
            pump(lambda: poweroff.current == Ready("challenge"), "Missed authentication change")
        assert menu.actions == [Action.LOGOUT, Action.REBOOT, Action.POWER_OFF]
        assert menu.numbers[Action.LOGOUT].get_text() == "1"
        assert menu.rows.get_selected_row() == menu.rows.get_row_at_index(0)
        keys("-k", "Up", "-k", "Return")
        assert menu.pending == Action.POWER_OFF and menu.window.get_focus() == menu.cancel
        keys("-k", "Escape", "-k", "2")
        assert menu.pending is None and menu.rows.get_selected_row() == menu.rows.get_row_at_index(1)
        keys("-k", "Return")
        assert menu.pending == Action.REBOOT
        restart.publish(Failed("Service unavailable"))
        assert menu.pending is None and menu.actions == [Action.LOGOUT, Action.POWER_OFF]
        assert menu.notes[Action.POWER_OFF].get_text() == "Authentication required"
        assert not menu.notes[Action.POWER_OFF].get_layout().is_ellipsized()
        keys("-k", "4", "-k", "Return")
        assert shell.prompt == menu and menu.pending is None
        perform.assert_not_called()
        keys("-k", "1")
        poweroff.publish(Absent("Not supported"))
        assert menu.actions == [Action.LOGOUT]
        assert not menu.numbers[Action.LOGOUT].get_visible() and "↑↓" not in menu.hints.get_text()
        keys("-k", "Return")
        assert menu.pending == Action.LOGOUT
        keys("-k", "Return")
        assert menu.pending is None
        perform.assert_not_called()
        menu.rows.emit("row-activated", menu.rows.get_row_at_index(0))
        assert menu.pending == Action.LOGOUT
        keys("-k", "Right", "-k", "Return")
        pump(lambda: not shell.prompt and not session.busy, "Log out did not finish")
        perform.assert_called_once_with(Action.LOGOUT)
        assert not any(device.listeners for device in caps.values())
        with patch.object(session, "busy", True), patch.object(shell.notifications, "error") as report:
            shell.action("session")
            assert shell.prompt is None
            report.assert_called_once()
        menu = open_menu()
        assert not menu.numbers[Action.LOGOUT].get_visible() and "↑↓" not in menu.hints.get_text()
        suspend.publish(Ready("yes"))
        assert not menu.numbers[Action.LOGOUT].get_visible() and menu.numbers[Action.LOGOUT].get_text() == "2"
        assert menu.rows.get_selected_row() == menu.rows.get_row_at_index(1)
        assert "↑↓" in menu.hints.get_text()
        keys("-k", "Up", "-k", "Return")
        pump(lambda: not shell.prompt and not session.busy, "Suspend did not finish")
        assert perform.call_count == 2
        perform.assert_called_with(Action.SUSPEND)
        shell.action("help")
        assert shell.help
        menu = open_menu()
        assert shell.help is None
        keys("-k", "2", "-k", "Return")
        assert menu.pending == Action.LOGOUT
        menu.close.grab_focus()
        keys("-k", "Return")
        pump(lambda: shell.prompt is None, "Close did not dismiss confirmation")
        assert perform.call_count == 2
        open_menu()
        keys(*shortcut)
        pump(lambda: shell.prompt is None, "Shortcut did not toggle session menu")
    print("Session availability, numbered selection, confirmation and suspend passed")


def exercise_power_modes() -> None:
    monitor, bar = list(shell.bars.views.items())[-1]
    assert bar.battery is not None
    assert "Change power mode" in (bar.battery.get_tooltip_text() or "")
    state = power.Profiles("balanced", ("power-saver", "balanced"))
    writes: list[str] = []
    release = Event()

    def service(mode: str | None = None) -> power.Profiles:
        nonlocal state
        if mode is not None:
            writes.append(mode)
            if not release.wait(5) or mode == "performance":
                raise PermissionError("Power mode rejected")
            state = power.Profiles(mode, state.available)
        return state

    with patch.object(power, "profiles", service):
        shell.system.power.refresh()
        pump(lambda: shell.system.power.current == Ready(state), "Power modes did not warm up")
        with patch.object(shell.system.power, "refresh", side_effect=AssertionError("Read on open")):
            bar.battery.clicked()
        panel = shell.prompt
        assert isinstance(panel, power.PowerMode)
        assert panel.active == "balanced"
        assert Layer.get_monitor(panel.window) == monitor
        assert tuple(panel.ticks) == state.available
        assert panel.ticks["balanced"].get_opacity() == 1
        keys("-k", "Down", "-k", "Return")
        pump(lambda: writes, "Enter did not request the selected mode")
        assert panel.active == "power-saver" and state.active == "balanced"
        release.set()
        pump(lambda: not panel.device.running, "Power change did not settle")
        assert state.active == "power-saver"

        # An external change also replaces the profile inventory. Keep vendor IDs intact.
        modes = ("balanced", "power-saver", "performance", *(f"vendor-{i}" for i in range(20)))
        state = power.Profiles("balanced", modes)
        shell.system.power.refresh()
        pump(lambda: tuple(panel.ticks) == modes, "Available profiles did not refresh")
        assert panel.active == "balanced" and writes == ["power-saver"]
        assert panel.rows.get_selected_row() == panel.rows.get_row_at_index(modes.index("power-saver"))
        keys("-k", "End")
        assert panel.rows.get_selected_row() == panel.rows.get_row_at_index(len(modes) - 1)
        state = power.Profiles("performance", modes)
        shell.system.power.refresh()
        pump(lambda: panel.active == "performance", "Power mode checkmark did not follow the device")
        assert panel.rows.get_selected_row() == panel.rows.get_row_at_index(len(modes) - 1)
        keys("-k", "Home", "-k", "Down", "-k", "Page_Down")
        row = panel.rows.get_selected_row()
        assert row and row.get_index() == 1 + panel.page_size
        assert panel.scroll.get_vadjustment().get_value() > 0
        assert panel.active == "performance" and writes == ["power-saver"]
        keys("-k", "space")
        pump(lambda: not panel.device.running, "Custom power mode did not settle")
        assert writes[-1] == modes[row.get_index()] == state.active
        keys("-k", "Page_Up", "-k", "Down", "-k", "Return")
        check_error(panel, "Could not change power mode")
        assert panel.active == state.active and writes[-1] == "performance"
        feed = shell.notifications.feed
        item = feed.history[panel.error_id]
        assert item.transient and panel.ticks[state.active].get_opacity() == 1
        shell.notifications.previews.pause_timer()
        item.remaining = 0.01
        shell.notifications.previews.start_timer()
        pump(lambda: item.id not in feed.history, "Transient error survived expiry")
        keys("-k", "Escape")
        pump(lambda: shell.prompt is None, "Escape did not dismiss power modes")
        keys("-M", "logo", "-M", "shift", "-k", "b", "-m", "shift", "-m", "logo")
        reopened = shell.prompt
        assert isinstance(reopened, power.PowerMode)
        pump(lambda: reopened.active == state.active, "Keyboard picker lost the active mode")
        with patch.object(power, "profiles", side_effect=TimeoutError()):
            shell.system.power.refresh()
            pump(lambda: not reopened.ticks, "Stale profiles after timeout")
            assert "too long" in reopened.message.get_text()
            keys("-k", "Tab")
            assert reopened.window.get_focus() == reopened.close and not reopened.hints.get_text()
        shell.system.power.refresh()
        pump(lambda: reopened.active == state.active, "Power picker did not recover in place")
        keys("-k", "Tab")
        assert reopened.window.get_focus() == reopened.rows
        keys("-k", "Tab", "-k", "Return")
        pump(lambda: shell.prompt is None, "Could not close power modes with Tab and Enter")
    print("Power mode discovery, keyboard navigation, optimistic changes and rollback passed")


def exercise_battery() -> None:
    theme = Gtk.IconTheme.get_default()
    for state in (1, 2, 4, 5):
        for level in range(0, 101, 10):
            icon = battery.Battery(level, state, 1).icon
            assert theme.has_icon(icon), icon

    # Serve a display device on the private session bus, with no host hardware.
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    props = {
        "Type": GLib.Variant("u", 2),
        "IsPresent": GLib.Variant("b", True),
        "Percentage": GLib.Variant("d", 63.7),
        "State": GLib.Variant("u", 2),
        "WarningLevel": GLib.Variant("u", 1),
    }
    fields = "".join(
        f'<property name="{key}" type="{value.get_type_string()}" access="read"/>'
        for key, value in props.items()
    )
    info = Gio.DBusNodeInfo.new_for_xml(
        f'<node><interface name="{battery.INTERFACE}">{fields}</interface></node>'
    )
    registration = bus.register_object(
        battery.PATH, info.interfaces[0], None, lambda *args: props[args[-1]]
    )
    owner = Gio.bus_own_name_on_connection(bus, battery.NAME, Gio.BusNameOwnerFlags.DO_NOT_QUEUE)
    bars = shell.bars
    assert shell.system.battery is not None
    shell.system.battery.stop()
    shell.system.battery = battery.BatteryMonitor(Gio.BusType.SESSION)
    for bar in bars.views.values():
        detach = shell.system.battery.subscribe(bar.set_battery)
        bar.window.connect("destroy", lambda _, detach=detach: detach())

    def update(**changes: int | float | bool) -> None:
        delta = {k: GLib.Variant(props[k].get_type_string(), v) for k, v in changes.items()}
        props.update(delta)
        bus.emit_signal(
            None,
            battery.PATH,
            "org.freedesktop.DBus.Properties",
            "PropertiesChanged",
            GLib.Variant("(sa{sv}as)", (battery.INTERFACE, delta, [])),
        )

    def expect(percent: str | None, icon: str = "", low: bool = False) -> None:
        for bar in bars.views.values():
            view = bar.battery
            assert view is not None
            pump(
                lambda: (
                    view.get_visible() == (percent is not None)
                    and (
                        percent is None
                        or view.percent.get_text() == percent
                        and view.icon.get_icon_name()[0] == icon
                    )
                ),
                f"Battery did not update to {percent} {icon}",
            )
            check_dividers(bar)
            if percent is not None:
                assert not view.percent.get_visible()
                assert view.get_preferred_width() == bar.inbox.get_preferred_width()
                assert view.get_style_context().has_class("low") == low
                assert percent in (view.get_tooltip_text() or "")

    try:
        expect("64%", "battery-level-60-symbolic")
        view = next(iter(bars.views.values())).battery
        assert view is not None and "Discharging" in (view.get_tooltip_text() or "")
        exercise_power_modes()
        update(State=1)
        expect("64%", "battery-level-60-charging-symbolic")
        update(Percentage=80, State=5)
        expect("80%", "battery-level-80-plugged-in-symbolic")
        update(Percentage=100, State=4)
        expect("100%", "battery-level-100-charged-symbolic")
        update(Percentage=8, State=2, WarningLevel=3)
        expect("8%", "battery-level-0-symbolic", low=True)
        update(Type=3)  # A desktop UPS is not a laptop battery.
        expect(None)
        update(Type=2, WarningLevel=1)
        expect("8%", "battery-level-0-symbolic")
        update(IsPresent=False)
        expect(None)
        update(IsPresent=True, Percentage=0)
        expect("0%", "battery-level-0-symbolic")
        Gio.bus_unown_name(owner)
        owner = 0
        expect(None)
    finally:
        if owner:
            Gio.bus_unown_name(owner)
        bus.unregister_object(registration)
        shell.system.battery.stop()
    print("Battery state, charging, low power and hidden dividers passed")


def check_bar_spacing(bar: TopBar, *, narrow: bool = False) -> None:
    # Allocate the strip without mapping another layer surface. Measure text
    # layouts and the 16px symbol boxes, including padding inside buttons.
    row = bar.window.get_child()
    assert isinstance(row, Gtk.Box)
    row.show_all()
    check_dividers(bar)
    bounds = Gdk.Rectangle()
    bounds.width = row.get_preferred_width()[0] if narrow else 1024
    bounds.height = 30
    row.size_allocate(bounds)

    def spans(widget: Gtk.Widget) -> Iterator[tuple[Gtk.Widget, int, int]]:
        if not widget.get_visible():
            return
        if isinstance(widget, Gtk.Container):
            for child in widget.get_children():
                yield from spans(child)
        elif isinstance(widget, Gtk.Label):
            x, _ = widget.get_layout_offsets()
            yield widget, x, x + widget.get_layout().get_pixel_size()[0]
        else:
            rect = widget.get_allocation()
            center = rect.x + rect.width // 2
            if isinstance(widget, Gtk.Separator):
                yield widget, center, center + 1
            else:
                assert isinstance(widget, (glyphs.Icon, Gtk.Image))
                yield widget, center - 8, center + 8

    left, *right = row.get_children()
    links = list(spans(left))
    controls = [span for section in right for span in spans(section)]
    assert links[0][1] == bounds.x + 13
    assert controls[-1][2] == bounds.width - 13
    for group in (links, controls):
        for (a, _, end), (b, start, _) in pairwise(group):
            if isinstance(a, Gtk.Separator) or isinstance(b, Gtk.Separator):
                gap = 13
            elif isinstance(a, Gtk.Label) or isinstance(b, Gtk.Label):
                gap = 8
            else:
                gap = 14  # Adjacent capture indicators
            assert start - end == gap, (a, b, start - end, gap)


def exercise_glyphs() -> None:
    # Measure the ink, not the allocation. Ignore faint antialiased edges.
    for scale in (1, 2):
        grid = glyphs.STATUS_GRID
        bounds = glyphs.IconSize(grid, grid, grid, scale)
        for glyph in (
            glyphs.SIGNAL[4],
            glyphs.SERVER,
            glyphs.BELL,
            glyphs.SLIDERS,
            glyphs.SCREEN,
            glyphs.MIC,
            glyphs.CAMERA,
            glyphs.MUTED_MIC,
        ):
            mask = glyph.mask(bounds)
            assert mask is glyph.mask(bounds)
            assert mask.get_width() == mask.get_height() == grid * scale
            stride = mask.get_stride()
            ink = [divmod(i, stride) for i, alpha in enumerate(mask.get_data()) if alpha >= 96]
            assert max(max(axis) - min(axis) + 1 for axis in zip(*ink, strict=True)) == 16 * scale

    assert glyphs.DEVICE.grid == glyphs.BRANCH.grid
    assert glyphs.RECOVER.grid == glyphs.PIN.grid == glyphs.CLOSE.grid
    print("Shared masks and top-bar glyph dimensions at 1× and 2× passed")


def exercise_topbar() -> None:
    ((monitor, bar),) = shell.bars.views.items()
    check_dividers(bar)
    icons = (
        bar.network.signal,
        bar.server.icon,
        bar.bell,
        bar.controls.get_child(),
        *bar.lamps.values(),
    )
    for icon in icons:
        assert isinstance(icon, glyphs.Icon)
        assert icon.size == icon.glyph.grid == glyphs.STATUS_GRID
    # Unmapped bars exercise both extremes without reserving extra screen space.
    compact = TopBar(
        shell.catalogue,
        monitor,
        {},
        shell.system.controls,
        options=BarOptions.from_settings(
            {
                "clock": {"enable": False, "showDate": True},
                "battery": {"enable": False},
                "keyboard": {"enable": False},
            }
        ),
    )
    assert compact.clock is None and compact.battery is None and compact.keyboard is None
    compact.network.display(links.Link("Offline"), "", "")
    check_bar_spacing(compact)
    compact.window.destroy()

    provider = StatusItem()
    muted = StatusItem()
    muted.publish(Status("Skydiving", "Muted", glyph=glyphs.MUTED_MIC))
    other = TopBar(
        shell.catalogue,
        monitor,
        {"first": provider, "second": muted},
        shell.system.controls,
        options=BarOptions.from_settings(
            {"clock": {"showDate": True}, "battery": {"showPercentage": True}}
        ),
    )
    assert other.clock is not None
    other.clock.show()
    for day, clock in (("2024-12-31", "23:59"), ("2025-01-01", "00:00")):
        instant = time.strptime(f"{day} {clock} UTC", "%Y-%m-%d %H:%M %Z")
        other.set_time(instant)
        assert other.clock.get_text() == f"{time.strftime('%d %b', instant)}  {clock}"
        assert other.clock.get_preferred_height()[0] <= bar.window.get_allocated_height()
        assert other.clock.get_tooltip_text() == time.strftime("%A, %d %B %Y · %Z", instant)
    assert other.battery is not None
    other.battery.display(battery.Battery(73, 2, 1))
    assert other.battery.icon.get_pixel_size() == 16
    assert other.battery.percent.get_visible() and other.battery.percent.get_text() == "73%"
    other.server.name.set_text("builder@atlas")
    other.server.show()
    other.network.display(links.Link("Ethernet"), "eth0", "")
    check_bar_spacing(other)
    other.network.display(links.Link("Studio", 72), "wlan0", "")
    other.battery.display(battery.Battery(8, 2, 3))
    check_bar_spacing(other, narrow=True)
    # Drop only optional metadata as the rail takes space. A network
    # change while compact must still leave a readable wired status.
    other.refit(519)
    assert time.strptime(other.clock.get_text(), "%H:%M") and other.battery.percent.get_visible()
    other.refit(439)
    assert not other.battery.percent.get_visible() and not other.network.name.get_visible()
    assert other.network.signal.get_tooltip_text() and other.network.signal.get_visible()
    other.network.display(links.Link("Ethernet"), "eth0", "")
    assert other.network.name.get_visible()
    other.refit(440)
    assert other.battery.percent.get_visible()
    other.refit(520)
    assert len(other.clock.get_text()) > 5
    other.refit(576)
    provider.publish(Status("", "Unavailable"))
    muted.publish(Status("", "Muted", glyph=glyphs.MUTED_MIC))
    other.battery.display(battery.Battery(100, 4, 1))
    check_bar_spacing(other)
    other.network.update(Failed("Unavailable"))
    other.battery.display(None)
    check_bar_spacing(other)
    other.window.destroy()
    pump(lambda: bar.window.get_allocated_width() == 1440, "Sidebar did not start collapsed")
    assert shell.window.get_allocated_width() == chrome.GRIP_WIDTH
    assert shell.window.get_allocated_height() == chrome.GRIP_HEIGHT
    keys("-M", "logo", "-k", "b", "-m", "logo")
    pump(lambda: bar.window.get_allocated_width() == 1440 - rail.WIDTH, "Bar did not clear the rail")
    assert not Catalogue(environment.state).appearance["collapsed"]
    assert shell.window.get_allocated_height() == 900
    height = bar.window.get_allocated_height()
    assert height == 30
    assert shell.sections["Active"].header.get_allocated_height() == height
    # The bell is centered in its hit area. The divider gap belongs outside it.
    inset = bar.bell.translate_coordinates(bar.inbox, 0, 0)
    assert (
        inset is not None
        and inset[0] * 2 + bar.bell.get_allocated_width() == bar.inbox.get_allocated_width()
    )
    buttons = (bar.inbox, bar.controls, bar.lamps[Source.MIC].button, bar.lamps[Source.CAMERA].button)
    for button in buttons:
        assert button is not None
        assert button.get_allocated_width() == bar.lamps[Source.SCREEN].get_allocated_width()
        margin = button.get_style_context().get_margin(button.get_state_flags())
        assert margin.top == margin.bottom == 3
    assert bar.clock is not None and time.strptime(bar.clock.get_text(), "%H:%M")
    rect = sway.query("get_workspaces")[0]["rect"]
    assert rect["x"] == rail.WIDTH + 5 and rect["y"] == height + 5
    assert shell.rail.handle is not None and shell.rail.edge is not None
    assert shell.rail.handle.get_accessible().get_name() == "Collapse sidebar"
    shell.rail.handle.clicked()
    pump(lambda: bar.window.get_allocated_width() == 1440, "Edge did not release space")
    assert sway.query("get_workspaces")[0]["rect"]["x"] == 5
    assert shell.window.get_allocated_height() == chrome.GRIP_HEIGHT
    assert shell.window.get_allocated_width() == chrome.GRIP_WIDTH
    assert Catalogue(environment.state).appearance["collapsed"]
    shell.rail.edge.clicked()
    pump(lambda: bar.window.get_allocated_width() == 1440 - rail.WIDTH, "Top bar covered the rail")
    shell.system.capture.publish(Ready(frozenset([Source.CAMERA, Source.MIC])))
    assert bar.lamps[Source.MIC].active and bar.lamps[Source.CAMERA].active
    assert not bar.lamps[Source.SCREEN].active
    shell.system.capture.publish(Failed("PipeWire unavailable"))
    assert not any(lamp.active for lamp in bar.lamps.values())
    print("Status strip, reserved space, clock and indicators passed")


def exercise_radio_signals() -> None:
    # Use the private session bus. The production watcher follows a unique
    # owner, filters noisy signals and coalesces a burst before calling BlueZ.
    model = shell.system
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    name = "org.example.TestRadio"
    calls: list[bool] = []
    powered = False

    def read(_: bool | None) -> RadioState:
        calls.append(powered)
        if not watch.owner:
            raise GLib.Error("No service")
        return RadioState(powered)

    def emit(key: str) -> None:
        bus.emit_signal(
            None,
            "/radio",
            dbus.PROPERTIES,
            "PropertiesChanged",
            GLib.Variant("(sa{sv}as)", (radios.ADAPTER, {}, [key])),
        )

    watch = dbus.Watch(
        name,
        lambda: model.schedule(model.bluetooth.refresh),
        model.signal,
        Gio.BusType.SESSION,
        properties=(radios.ADAPTER,),
    )
    owner = Gio.bus_own_name_on_connection(bus, name, Gio.BusNameOwnerFlags.DO_NOT_QUEUE)
    try:
        with patch.object(radios, "bluetooth", read):
            pump(lambda: model.bluetooth.current == Ready(RadioState(False)), "Missed owner")
            calls.clear()
            powered = True
            for _ in range(100):
                emit("Powered")
            pump(lambda: model.bluetooth.current == Ready(RadioState(True)), "Missed radio burst")
            assert calls == [True] and shell.prompt is None
            calls.clear()
            emit("Discovering")
            # A round trip on the same bus drains the irrelevant signal first.
            Gio.bus_unown_name(owner)
            owner = 0
            pump(
                lambda: isinstance(model.bluetooth.current, Failed),
                "Service loss looked like no adapter",
            )
            assert calls == [True]
            owner = Gio.bus_own_name_on_connection(bus, name, Gio.BusNameOwnerFlags.DO_NOT_QUEUE)
            pump(
                lambda: model.bluetooth.current == Ready(RadioState(True)),
                "No recovery on restart",
            )
            shell.action("controls")
            panel = shell.prompt
            assert isinstance(panel, Controls) and panel.bluetooth.get_active()
            panel.dismiss()
            pump(lambda: shell.prompt is None, "Failed to close warm panel")
    finally:
        watch.stop()
        if owner:
            Gio.bus_unown_name(owner)
    print("Closed-panel radio updates, burst coalescing and D-Bus owner recovery passed")


def warm_controls() -> None:
    model = shell.system
    devices = (model.wifi, model.mobile, model.bluetooth, model.audio, model.light)
    for device in devices:
        device.refresh()
    pump(
        lambda: (
            not any(
                d.running for d in (*devices, *model.audio.levels.values(), *model.light.levels.values())
            )
        ),
        "System state did not settle with controls closed",
    )


def exercise_controls() -> None:
    (bar,) = shell.bars.views.values()
    speaker = Sink(11, 123, "Speakers", "Built-in")
    with (
        patch.object(shell.system.audio, "monitor", SimpleNamespace(sinks=(speaker,))),
        patch.object(sound, "default_sink", return_value=speaker.ident),
        patch.object(radios, "mobile", return_value=None),
        patch.object(radios, "wireless", return_value=RadioState(True, "Studio")) as wifi,
        patch.object(radios, "bluetooth", return_value=None),
        patch.object(displays, "discover", return_value=()),
        patch.object(sound, "volume", return_value=Level(42)) as audio,
    ):
        warm_controls()
        before = wifi.call_count, audio.call_count
        keys("-M", "logo", "-k", "c", "-m", "logo")
        assert before == (wifi.call_count, audio.call_count)
        panel = shell.prompt
        assert isinstance(panel, Controls)
        pump(
            lambda: panel.transition.value == 1 and panel.volume.get_sensitive(), "Controls did not open"
        )
        check_centered(panel)
        check_heading(panel.heading)
        assert panel.wifi.get_active() and not panel.bluetooth.get_sensitive()
        assert not panel.brightness.get_sensitive() and panel.volume.scale.get_value() == 42
        assert panel.brightness.scale.get_allocation().x == panel.volume.scale.get_allocation().x
        assert panel.visible_tiles == (panel.wifi, panel.quiet)
        assert not panel.light.picker.get_visible() and not panel.audio.picker.get_visible()
        assert panel.wifi.detail.get_text() == "Studio"
        assert not panel.quiet.detail.get_text()
        wifi.return_value = RadioState(False)
        panel.wifi.clicked()
        assert panel.wifi.get_style_context().has_class("pending")
        assert panel.wifi.detail.get_text() == "Studio"
        assert panel.wifi.get_accessible().get_name() == "Wi-Fi · Turning off… · Studio"
        pump(lambda: panel.wifi.get_tooltip_text() == "Wi-Fi · Off", "Wireless did not turn off")
        assert not panel.wifi.get_style_context().has_class("pending")
        wifi.assert_any_call(False)

        def refuse_write(on: bool | None = None) -> RadioState:
            if on is not None:
                raise PermissionError("Denied")
            return RadioState(False)

        wifi.side_effect = refuse_write
        panel.wifi.clicked()
        assert panel.wifi.get_active()
        check_error(panel, "Could not change Wi-Fi")
        pump(lambda: not panel.wifi.get_active(), "Failed change did not restore Wi-Fi state")
        shell.notifications.remove(panel.error_id)
        # Tab skips the unavailable backlight and lands on the speaker, then volume.
        panel.quiet.grab_focus()
        keys("-k", "Tab")
        assert panel.window.get_focus() == panel.volume.mute
        keys("-M", "shift", "-k", "Tab", "-m", "shift")
        assert panel.window.get_focus() == panel.quiet
        keys("-k", "Tab", "-k", "Tab")
        assert panel.window.get_focus() == panel.volume.scale
        audio.return_value = Level(43)
        keys("-k", "Right")
        audio.assert_any_call(speaker, 43, muted=None)
        assert panel.volume.scale.get_value() == 43
        audio.return_value = Level(42)
        keys("-k", "Left")
        audio.assert_any_call(speaker, 42, muted=None)
        assert panel.volume.scale.get_value() == 42
        mute = panel.volume.mute
        assert mute
        # The first write is in flight until GTK dispatches its callback. A
        # mute during a drag must preserve the last position, skipping the rest.
        audio.return_value = Level(60, True)
        for percent in (45, 50, 60):
            panel.volume.scale.set_value(percent)
        mute.clicked()
        assert mute.get_tooltip_text() == "Unmute"
        assert panel.volume.scale.get_value() == 60
        pump(lambda: not panel.audio.rows[speaker].device.running, "Mute state did not update")
        assert mute.get_tooltip_text() == "Unmute"
        audio.assert_any_call(speaker, None, muted=True)
        audio.assert_any_call(speaker, 60, muted=None)
        assert all(args.args != (speaker, 50) for args in audio.call_args_list)
        panel.quiet.grab_focus()
        keys("-k", "space")
        pump(lambda: bar.bell.quiet, "Space did not toggle Do Not Disturb")
        # The notification must survive dismissal and Do Not Disturb.
        release = Event()

        def late_failure(target: Sink, percent: int | None, *, muted: bool | None) -> Level:
            if percent is not None:
                assert release.wait(5)
                raise PermissionError("Output unavailable")
            return Level(60, True)

        audio.side_effect = late_failure
        panel.volume.scale.set_value(33)
        assert panel.volume.scale.get_value() == 33
        keys("-M", "logo", "-k", "c", "-m", "logo")
        pump(lambda: shell.prompt is None, "Super+C did not dismiss controls")
        assert not shell.system.audio.levels[speaker].listeners
        release.set()
        feed = shell.notifications.feed
        pump(
            lambda: any(n.title == "Could not change volume on Speakers" for n in feed.history.values()),
            "Lost error after closing controls",
        )
        late = next(n for n in feed.history.values() if n.title == "Could not change volume on Speakers")
        assert late.urgent and late.body
        shell.notifications.remove(late.id)
        audio.side_effect = None
        ident = shell.notifications.push(Notice("Mail", "New message", ""))
        assert ident in shell.notifications.feed.history and ident not in shell.notifications.feed.queue
        shell.notifications.remove(ident)
        bar.controls.clicked()
        reopened = shell.prompt
        assert isinstance(reopened, Controls) and reopened.quiet.get_active()
        reopened.quiet.clicked()
        assert not bar.bell.quiet
        keys("-k", "Escape")
        pump(lambda: shell.prompt is None, "Esc did not close controls")
    print("System controls, keyboard, missing devices, failed writes and Do Not Disturb passed")


def exercise_targets() -> None:
    assert [tile_row_sizes(n) for n in range(1, 7)] == [(1,), (2,), (3,), (2, 2), (3, 2), (3, 3)]
    sinks = tuple(Sink(i, i + 100, f"Output {i}", "USB") for i in range(7))
    monitor = SimpleNamespace(sinks=sinks)
    laptop = displays.Display("eDP-1", "Built-in", "Laptop panel", Path("/panel"), backlight="intel")
    screen = displays.Display("DP-1", "Studio", "DP-1", Path("/screen"), backlight="studio")
    projector = displays.Display("HDMI-A-1", "Projector", "HDMI", Path("/projector"), bus="7")
    connected = (
        displays.Output(laptop, (-1280, 0)),
        displays.Output(screen, (0, 0)),
        displays.Output(projector, (1440, 0)),
    )
    default = sinks[0]
    switch = Event()

    def select(target: Sink | None = None) -> int:
        nonlocal default
        if target:
            assert switch.wait(5)
            if target == sinks[4]:
                raise PermissionError("Output rejected")
            default = target
        return default.ident

    laptop_ticks = 12

    def light(target: displays.Display, percent: int | None = None) -> Level:
        nonlocal laptop_ticks
        if target == projector:
            raise OSError("Not supported")
        if percent == 36:
            raise PermissionError("Backlight rejected")
        if target == laptop:
            if percent is not None:
                laptop_ticks = round(percent * 16 / 100)
            return Level(round(laptop_ticks * 100 / 16), maximum=16)
        return Level(percent or 41)

    with (
        patch.object(radios, "wireless", return_value=RadioState(True, "Studio")) as wifi,
        patch.object(radios, "mobile", return_value=RadioState(False)) as mobile,
        patch.object(
            radios, "bluetooth", return_value=RadioState(True, "Headphones")
        ) as bluetooth,
        patch.object(shell.system.audio, "monitor", monitor),
        patch.object(sound, "default_sink", side_effect=select) as lookup,
        patch.object(sound, "select_sink", side_effect=select),
        patch.object(sound, "volume", return_value=Level(43)) as volume,
        patch.object(displays, "discover", return_value=connected) as outputs,
        patch.object(displays, "brightness", side_effect=light) as brightness,
    ):
        warm_controls()
        before = outputs.call_count, brightness.call_count, volume.call_count
        with patch.object(sway, "query", side_effect=AssertionError("Sway query on open")):
            shell.action("controls")
        assert before == (outputs.call_count, brightness.call_count, volume.call_count)
        panel = shell.prompt
        assert isinstance(panel, Controls)
        audio, light_group = panel.audio, panel.light
        pump(
            lambda: (
                panel.transition.value == 1
                and len(panel.visible_tiles) == 4
                and panel.brightness.is_sensitive()
                and panel.volume.is_sensitive()
                and all(r.level for r in audio.rows.values())
            ),
            "No targets",
        )
        assert len(panel.tiles.get_children()) == 2
        assert panel.bluetooth.detail.get_text() == "Headphones"
        check_leading(panel.bluetooth.caption, panel.bluetooth.detail)
        assert panel.mobile.single.get_mapped() and not panel.mobile.detail.get_mapped()
        width = panel.body.get_allocated_width()
        height = panel.mobile.get_allocated_height()
        assert light_group.selected == screen and panel.brightness.scale.get_value() == 41
        with patch.dict(shell.catalogue.appearance, motion=False):
            panel.mobile.clicked()
            assert not panel.mobile.get_style_context().has_class("pulse")
        assert panel.mobile.pending is True
        pump(lambda: mobile.call_count >= 2, "Mobile data toggle was not submitted")
        assert panel.mobile.get_style_context().has_class("pending")
        mobile.return_value = RadioState(True, "Vodafone · 5G")
        pump(lambda: panel.mobile.pending is None, "Mobile toggle did not settle")
        assert panel.mobile.get_active()
        assert panel.mobile.detail.get_text() == "Vodafone · 5G"
        assert panel.mobile.get_allocated_height() == height
        long_name = "Studio wireless noise cancelling headphones, second floor"
        bluetooth.return_value = RadioState(True, long_name.replace(" ", "\n", 1))
        wifi.return_value = RadioState(True, "Not connected")
        shell.system.bluetooth.refresh()
        shell.system.wifi.refresh()
        pump(
            lambda: (
                panel.bluetooth.detail.get_layout().is_ellipsized()
                and panel.wifi.detail.get_text() == "Not connected"
            ),
            "Long names were not truncated",
        )
        assert panel.bluetooth.get_tooltip_text() == f"Bluetooth · On · {long_name}"
        assert panel.bluetooth.get_accessible().get_name() == panel.bluetooth.get_tooltip_text()
        assert panel.body.get_allocated_width() == width
        assert panel.wifi.get_active()
        mobile.side_effect = TimeoutError()
        shell.system.mobile.refresh()
        pump(lambda: isinstance(shell.system.mobile.current, Failed), "Read failure was lost")
        assert panel.mobile in panel.visible_tiles and not panel.mobile.get_sensitive()
        assert "too long" in panel.mobile.detail.get_text()
        mobile.side_effect = None
        mobile.return_value = None
        shell.system.mobile.refresh()
        pump(lambda: len(panel.visible_tiles) == 3, "Absent modem did not disappear")
        assert len(panel.tiles.get_children()) == 1
        pump(
            lambda: (
                panel.bluetooth.get_allocated_height() > height
                and panel.bluetooth.detail.get_layout().is_ellipsized()
            ),
            "Wide name resized the three-tile grid",
        )
        assert panel.body.get_allocated_width() == width
        audio.picker.clicked()
        pump(lambda: audio.scroll.get_mapped(), "Sound chooser did not open")
        assert panel.window.get_focus() == audio.rows[sinks[0]].choose
        assert audio.rows[sinks[0]].widget.get_style_context().has_class("chosen")
        keys("-M", "shift", "-k", "Tab", "-m", "shift")
        assert panel.window.get_focus() == audio.back
        assert "Back" in panel.hint.get_text() and "Select" not in panel.hint.get_text()
        keys("-k", "Down")
        assert panel.window.get_focus() == audio.rows[sinks[0]].choose
        scale = audio.rows[sinks[0]].slider.scale
        scroll_down(scale)
        pump(lambda: audio.scroll.get_vadjustment().get_value() > 0, "Wheel did not scroll devices")
        assert panel.window.get_focus() == audio.rows[sinks[0]].choose
        assert default == sinks[0] and scale.get_value() == 43
        keys("-k", "Page_Down")
        assert panel.window.get_focus() == audio.rows[sinks[3]].choose
        assert audio.scroll.get_vadjustment().get_value() > 0
        keys("-k", "Page_Up", "-k", "Up")
        assert panel.window.get_focus() == audio.rows[sinks[-1]].choose
        keys("-k", "Down", "-k", "Down")
        headphones = audio.rows[sinks[1]]
        volume.return_value = Level(21)
        headphones.slider.scale.set_value(21)
        pump(lambda: not headphones.device.running, "Output volume did not settle")
        volume.assert_any_call(sinks[1], 21, muted=None)
        assert default == sinks[0] and panel.volume.scale.get_value() == 43
        keys("-k", "Return")
        assert panel.page is None and audio.selected == sinks[1] and default == sinks[0]
        # Even a new subscriber joining mid-write must follow the confirmed route.
        levels = []
        detach = shell.system.audio.subscribe_default_level(levels.append)
        assert levels == [Ready(Level(43))]
        switch.set()
        pump(lambda: not audio.inventory.running, "Output selection did not return")
        assert audio.selected == default == sinks[1]
        assert levels[-1] == Ready(Level(21))
        volume.return_value = Level(43)
        assert panel.window.get_focus() == audio.picker
        assert audio.rows[sinks[1]].widget.get_style_context().has_class("chosen")
        audio.picker.clicked()
        audio.rows[sinks[4]].choose.clicked()
        assert panel.page is None and audio.selected == sinks[4]
        check_error(panel, "Could not change sound output")
        pump(
            lambda: audio.selected == sinks[1] and not audio.inventory.running,
            "Default output was not restored",
        )
        shell.notifications.remove(panel.error_id)

        # A failed volume change must never route sound to the louder device.
        def deny_level(target: Sink, percent: int | None, *, muted: bool | None) -> Level:
            if percent is not None:
                raise PermissionError("Cannot lower the volume")
            return Level(43)

        volume.side_effect = deny_level
        audio.picker.clicked()
        other = audio.rows[sinks[3]]
        other.slider.scale.set_value(12)
        other.choose.clicked()
        assert audio.selected == sinks[3] and panel.volume.scale.get_value() == 12
        check_error(panel, "Could not change volume on Output 3")
        pump(lambda: audio.selected == sinks[1], "Rejected level switched the output")
        assert default == sinks[1]
        shell.notifications.remove(panel.error_id)
        volume.side_effect = None
        audio.start_drag()
        default = sinks[2]
        shell.system.audio.refresh()
        pump(lambda: audio.selected == sinks[2], "External output change did not arrive")
        panel.volume.scale.set_value(92)
        audio.end_drag()
        assert all(args.args != (sinks[2], 92) for args in volume.call_args_list)
        assert panel.volume.scale.get_value() == 43
        panel.brightness.scale.set_value(36)
        assert panel.brightness.scale.get_value() == 36
        assert light_group.rows[screen].percent.get_text() == "36%"
        check_error(panel, "Could not change brightness on Studio")
        pump(lambda: panel.brightness.scale.get_value() == 41, "Rejected brightness did not roll back")
        shell.notifications.remove(panel.error_id)
        light_group.picker.clicked()
        assert "Select" in panel.hint.get_text().split() and "Device" in panel.hint.get_text()
        assert not light_group.rows[projector].choose.is_sensitive()
        assert light_group.rows[projector].reason.get_visible()
        row_before_error = light_group.rows[screen]
        outputs.side_effect = TimeoutError()
        shell.system.light.refresh()
        pump(lambda: light_group.failed, "Missing display inventory error")
        assert panel.page is light_group and not light_group.listing.is_sensitive()
        assert light_group.rows[screen] is row_before_error
        outputs.side_effect = None
        shell.system.light.refresh()
        pump(lambda: light_group.listing.is_sensitive(), "Display inventory did not recover")
        assert light_group.rows[screen] is row_before_error
        light_group.focus_selected()
        # A single keypress must cross an actual tick on a 16-step panel.
        keys("-k", "Up", "-k", "Tab", "-k", "Right")
        assert panel.window.get_focus() == light_group.rows[laptop].slider.scale
        assert "Adjust" in panel.hint.get_text() and "Select" not in panel.hint.get_text().split()
        pump(lambda: not light_group.rows[laptop].device.running, "Coarse brightness did not settle")
        assert light_group.rows[laptop].slider.scale.get_value() == 81
        keys("-k", "Left")
        pump(lambda: not light_group.rows[laptop].device.running, "Brightness write did not settle")
        brightness.assert_any_call(laptop, 81)
        brightness.assert_any_call(laptop, 75)
        assert light_group.selected == screen
        assert light_group.rows[screen].widget.get_style_context().has_class("chosen")
        light_group.rows[laptop].choose.clicked()
        assert panel.brightness.scale.get_value() == 75
        keys("-M", "shift", "-k", "Tab", "-m", "shift", "-k", "Left")
        assert panel.brightness.scale.get_value() == 69
        keys("-k", "Right")
        assert panel.brightness.scale.get_value() == 75
        light_group.picker.clicked()
        keys("-k", "Escape")
        assert panel.page is None and panel.window.get_focus() == light_group.picker
        outputs.return_value = (connected[1],)
        monitor.sinks = (sinks[0],)
        shell.system.audio.refresh()
        shell.system.light.refresh()
        pump(lambda: laptop not in light_group.rows and len(audio.rows) == 1, "Removed target retained")
        assert not panel.brightness.is_sensitive() and light_group.picker.get_visible()
        assert not panel.volume.is_sensitive()
        assert isinstance(levels[-1], Failed)
        lookup.side_effect = TimeoutError()
        shell.system.audio.refresh()
        pump(lambda: not shell.system.audio.running, "Default lookup did not settle")
        assert isinstance(levels[-1], Failed) and "too long" in levels[-1].message
        monitor.sinks = ()
        shell.system.audio.refresh()
        pump(lambda: isinstance(levels[-1], Absent), "Empty graph was not reported")
        detach()
        # Exercise the dense grid with future controls and long device names.
        for name, sizes in (("Hotspot", [2, 2]), ("Airplane", [3, 2]), ("VPN", [3, 3])):
            device = Radio(
                shell.system.pool, shell.device_error, name, lambda _: RadioState(True, long_name)
            )
            tile = panel.radio(name, glyphs.WIFI, device)
            device.refresh()
            pump(
                lambda: tile.get_allocated_width() > 1 and tile.detail.get_layout().is_ellipsized(),
                "New tile did not fit",
            )
            assert [
                len(row.get_children()) for row in panel.tiles.get_children() if isinstance(row, Gtk.Box)
            ] == sizes
            assert panel.body.get_allocated_width() == width
        keys("-k", "Escape")
        pump(lambda: shell.prompt is None, "Controls did not close")
    print("Hardware grid, pending state, paging, independent levels, selection and unplug passed")


def exercise_status_icons() -> None:
    task = Task(uid(), "Example", "/project", "/project", ["kitty"])
    for outcome, title in (("complete", "Done"), ("failed", "Failed"), ("stopped", "Stopped")):
        task.update(outcome)
        state = shell.activity.status(task)
        (icon,) = state.get_children()
        assert isinstance(icon, StatusIcon) and icon.kind == outcome
        assert state.get_tooltip_text() == icon.get_accessible().get_name() == title
    task.update("working")
    for motion in (True, False):
        with patch.dict(shell.catalogue.appearance, motion=motion):
            state = shell.activity.status(task)
            indicator, elapsed = state.get_children()
            assert isinstance(indicator, StatusIcon) and indicator.kind == "running"
            assert state.get_tooltip_text() == "Working"
            assert indicator.get_accessible().get_name() == "Working"
            assert isinstance(elapsed, Gtk.Label) and elapsed.get_text() == task.elapsed
    task.update("attention", "Choose a branch")
    state = shell.activity.status(task)
    (icon,) = state.get_children()
    assert isinstance(icon, StatusIcon) and icon.kind == "attention"
    assert state.get_tooltip_text() == task.attention
    print("Task icons, elapsed time, attention and reduced motion passed")


def delay_refresh() -> concurrent.futures.Future[list[sway.Node]]:
    model = shell.desktops
    pump(lambda: model.read is None, "Workspace reads did not settle")
    delayed = concurrent.futures.Future[list[sway.Node]]()
    with patch.object(model.pool, "submit", return_value=delayed):
        model.refresh()
    assert model.read is delayed
    return delayed


def exercise_subscription() -> None:
    home, saved = shell.catalogue.tasks
    stream = shell.events.stream
    assert stream
    stream.close()
    sway.switch(saved)
    pump(lambda: shell.current is saved, "Missed native workspace switch during reconnect")
    assert shell.events.stream is not stream

    # Hold a passive read across real key bindings. Privacy keys must work
    # immediately and cancel the pending selection before Super is released.
    with (
        patch.object(shell.system.controls[Source.MIC], "toggle") as mic,
        patch.object(shell.system.controls[Source.CAMERA], "toggle") as camera,
        patch.object(shell, "open") as opened,
    ):
        delayed = delay_refresh()
        keys("-M", "logo", "-k", "Down", "-k", "m", "-m", "logo")
        pump(lambda: mic.called, "Microphone shortcut waited for workspace discovery")
        delayed.set_result(sway.query("get_workspaces"))
        pump(lambda: shell.desktops.read is None, "Workspace shortcut did not settle")
        opened.assert_not_called()
        assert shell.guide is None

        # A second focus event must not swallow or replay the camera key.
        # The close shortcut after that event belongs to the new workspace.
        delayed = delay_refresh()
        keys("-M", "logo", "-k", "v", "-m", "logo")
        pump(lambda: camera.called, "Camera shortcut waited for workspace discovery")
        sway.switch(home)
        pump(lambda: shell.desktops.dirty, "Focus change did not reach pending workspace read")
        keys("-M", "logo", "-M", "shift", "-k", "q", "-m", "shift", "-m", "logo")
        pump(lambda: shell.desktops.has_waiting_actions, "Close did not wait for focus")
        assert shell.prompt is None
        delayed.set_result([])
        pump(lambda: shell.current is home, "Focus change was lost")
        mic.assert_called_once()
        camera.assert_called_once()
    pump(lambda: shell.prompt is not None, "Binding did not resume after focus refresh")
    assert isinstance(shell.prompt, ConfirmClose) and shell.prompt.task is home
    shell.prompt.dismiss()
    pump(lambda: shell.prompt is None, "Could not cancel close after reconnect")
    print("Sway reconnect, immediate privacy keys and workspace shortcut ordering passed")


def written(path: Path) -> bool:
    # The shell creates the file before the command writes to it.
    return path.exists() and path.stat().st_size > 0


def claim_control(task: Task) -> None:
    assert task.id not in shell.control.owners
    keys("atowmctl lock", "-k", "Return")
    pump(lambda: task.id in shell.control.owners, "Terminal could not claim control")


def exercise_home() -> None:
    home, saved = shell.catalogue.tasks
    assert shell.current is home and home.cwd == str(Path.home()) and not home.project
    assert not sway.windows(sway.subtree(home))
    assert shell.output(home) == "HEADLESS-1"
    assert shell.workspaces() == [home, saved]
    assert home in Catalogue(environment.state).tasks
    keys("-M", "logo", "-k", "Return", "-m", "logo")
    pump(lambda: sway.windows(sway.subtree(home)), "First Home terminal did not open")
    claim_control(home)
    token = shell.control.owners[home.id]
    with patch.object(shell.notifications, "error") as report:
        shell.close_workspace(saved)
        shell.action("close-workspace")
        assert shell.prompt is None and home.id not in shell.closing
        report.assert_called_once()
        assert "Super+N" in report.call_args.args[1]
        pump(lambda: saved not in shell.catalogue.tasks, "Background close did not finish")
        try:
            shell.control.prepare({"op": "close", "token": token})
        except ValueError as error:
            assert "Super+N" in str(error)
        else:
            raise AssertionError("Controller could close the last workspace")
        assert report.call_count == 2 and not shell.closing
    assert shell.control.owners[home.id] == token and sway.windows(sway.subtree(home))
    owned, preset = Mock(task=home, token=token), Mock(task=home, token=None)
    with patch.object(shell, "placements", {owned, preset}):
        shell.control.prepare({"op": "unlock", "token": token})
    owned.cancel.assert_called_once()
    preset.cancel.assert_not_called()
    keys("-M", "logo", "-k", "Return", "-m", "logo")
    pump(lambda: len(sway.windows(sway.subtree(home))) == 2, "Second terminal missing")
    assert home.id not in shell.control.owners, "Extra terminal took over an unlocked workspace"
    shell.control.prepare({"op": "lock", "token": token})
    keys("-M", "logo", "-k", "q", "-m", "logo")
    pump(lambda: len(sway.windows(sway.subtree(home))) == 1, "Second terminal stayed open")
    keys("-M", "logo", "-k", "q", "-m", "logo")
    pump(lambda: home.id not in shell.control.owners, "Home controller did not exit")
    assert shell.current is home and Catalogue(environment.state).tasks == [home]
    assert not shell.catalogue.history
    with patch.object(shell, "spawn") as spawn:
        shell.change(home, "snooze")
        fresh = shell.current
        assert fresh is not home and fresh.is_home and home.status == "snoozed"
        assert Catalogue(environment.state).tasks == [fresh, home]
        assert not sway.windows(sway.subtree(fresh))
        shell.action("back")
        assert shell.current is fresh, "Back woke a snoozed workspace"
        shell.open(home)
        shell.open(fresh)
        middle = shell.catalogue.add_home()
        shell.open(middle)
        shell.open(home)
        shell.sync(force=True)
        assert shell.recent == [home, middle, fresh]
        shell.close_workspace(middle)
        pump(lambda: middle not in shell.catalogue.tasks, "Background close did not finish")
        assert shell.recent == [home, fresh]
        shell.change(home, "snooze")
        assert shell.current is fresh and home.status == "snoozed"
        shell.open(home)
        shell.action("back")
        assert shell.current is fresh
        shell.close_workspace(fresh)
        with patch.object(sway, "prepare_tab") as prepare:
            shell.action("tab")
            prepare.assert_not_called()
        pump(lambda: fresh not in shell.catalogue.tasks, "Focused close did not finish")
        assert shell.recent == [home]
        # A new numbered Sway desktop can reuse the same saved workspace
        # even after its title has changed.
        shell.change(home, "title", "Scratchpad")
        sway.command("rename workspace to 1")
        shell.sync()
        assert shell.recent == shell.catalogue.tasks == [home]
        assert sway.subtree(home) and shell.current.title == "Scratchpad"
        shell.change(home, "title", "Home")
        spawn.assert_not_called()
    shell.catalogue.tasks.append(saved)
    shell.catalogue.save()
    shell.sidebar()
    print("Empty Home, explicit control, concurrent close and last workspace guard passed")


def check_section_join(section: rail.Section, *, stacked: bool) -> None:
    # Sample the displayed frame. A fresh draw would miss a stale corner on
    # a stationary header when the section above it opens or closes.
    inner = rail.WIDTH - chrome.RIM
    cyan = tuple(bytes.fromhex(COLORS["glassLight"][1:]))

    def painted() -> bool:
        y = section.get_allocation().y
        region = f"{inner - 6},{y - 3} 12x9"
        ppm = subprocess.check_output(["grim", "-t", "ppm", "-g", region, "-"])
        pixels = batched(ppm.split(b"\n", 3)[3], 3)
        rows = list(batched(pixels, 12))
        if stacked:
            # Both bevels run straight to the outer rim, with no stray selection corner.
            return rows[7][0] == cyan and all(len(set(row)) == 1 for row in rows)
        # The cyan stripe turns up into the divider beside a visible row.
        return rows[7][0] == rows[0][10] == cyan and rows[7][10] != cyan

    pump(painted, f"Incorrect join above {section.name} ({stacked=})")


def exercise_floating_toggle_row(sidebar: rail.Rail) -> None:
    task = Task(uid(), "Project", "", str(Path.home()), ["kitty"])
    ui = Mock(rail=sidebar, visible={})
    ui.activity.content.side_effect = lambda _: Gtk.Label(label="Project\nWorkspace")
    active = sidebar.sections["Active"]
    active.sync(ui, {task.id: task}, animate=False)
    row = active.members[task.id]
    pump(
        lambda: row.get_allocated_width() > 1 and row.insets == (0, 0) and sidebar.clearance is None,
        "Workspace row did not settle at the edge",
    )
    # Click just inside the rim on the project line, well above the toggle.
    point = row.translate_coordinates(sidebar.window, rail.WIDTH - chrome.RIM - 7, 15)
    assert point is not None
    with input_devices():
        sway.command(f"seat seat0 cursor set {point[0]} {point[1]}")
        pump(lambda: row.open_button.get_state_flags() & Gtk.StateFlags.PRELIGHT, "Dead row edge")
        sway.command("seat seat0 cursor press button1")
        sway.command("seat seat0 cursor release button1")
        pump(lambda: ui.open.called, "Click at the right edge did not open the workspace")
        ui.open.assert_called_once_with(task)
        exercise_task_menu(row)
        exercise_toggle_clearance(sidebar, ui, task)


def exercise_toggle_clearance(sidebar: rail.Rail, ui: Mock, first: Task) -> None:
    active, handle = sidebar.sections["Active"], sidebar.handle
    assert handle is not None

    def beside(widget: Gtk.Widget) -> bool:
        origin = widget.translate_coordinates(handle, 0, 0)
        return origin is not None and -widget.get_allocated_height() < origin[1] < chrome.GRIP_HEIGHT

    def clear(row: rail.Row) -> bool:
        # Only a trigger level with the toggle gives up the edge.
        width = row.actions.get_allocated_width()
        right = row.actions.translate_coordinates(row, width, 0)
        inset = chrome.GRIP_WIDTH - chrome.RIM if beside(row.actions) else 0
        return right is not None and row.get_allocated_width() - right[0] == inset

    def rows() -> list[rail.Row]:
        return list(active.members.values())

    def fill(count: int) -> None:
        tasks = [first, *(replace(first, id=uid()) for _ in range(count - 1))]
        active.sync(ui, {task.id: task for task in tasks}, animate=False)
        pump(lambda: all(map(clear, rows())) and any(beside(row.actions) for row in rows()), "Rows not clear")
        assert not beside(rows()[0]) and active.count.get_margin_end() == 0

    def scroll(row: rail.Row, top: int) -> None:
        """Bring the top of the row's trigger to a height relative to the toggle."""
        origin = row.actions.translate_coordinates(handle, 0, 0)
        assert origin is not None
        adjustment = active.scroll.get_vadjustment()
        adjustment.set_value(adjustment.get_value() + origin[1] - top)
        pump(lambda: all(map(clear, rows())), "Scrolled rows kept their old inset")
        moved = row.actions.translate_coordinates(handle, 0, 0)
        assert moved is not None and moved[1] == top

    height = rows()[0].get_allocated_height()
    fill(4 * active.get_allocated_height() // height)
    # Both insets apply to a menu that is already built.
    row = rows()[len(rows()) // 2]
    trigger = row.actions.get_allocated_height()
    scroll(row, 0)
    assert beside(row.actions)
    exercise_task_menu(row)
    scroll(row, -trigger - 100)
    assert not beside(row)
    exercise_task_menu(row)
    # The bottom of a row can reach the toggle while its trigger is still above it.
    scroll(row, -trigger)
    assert beside(row) and row.insets[1] == 0


def exercise_sidebar_options() -> None:
    mixed = Keybindings({"guideHold": ["Super"], "new": ["Alt+N"], "launcher": ["Super+D"]})
    for button, hints, bindings in (
        (False, True, DEFAULTS), (True, False, DEFAULTS), (False, False, DEFAULTS),
        (False, True, mixed),
        (True, True, Keybindings({})), (False, True, Keybindings({})),
    ):
        options = rail.Options(showToggleButton=button, showShortcutHints=hints)
        window = Gtk.Window(decorated=False)
        Layer.init_for_window(window)
        for edge in (Layer.Edge.LEFT, Layer.Edge.BOTTOM):
            Layer.set_anchor(window, edge, True)
        sidebar = rail.Rail(
            window, Catalogue(environment.state), lambda: sidebar.collapse(sidebar.expanded), options, bindings
        )
        window.add(sidebar)
        sidebar.show_all()
        try:
            sidebar.collapse(True)
            assert not sidebar.expanded and window.get_visible() == button
            assert (sidebar.edge is not None) == (sidebar.handle is not None) == button
            sidebar.collapse(False)
            assert sidebar.expanded
            last = next(w for w in reversed(sidebar.body.get_children()) if w.get_visible())
            if bindings is mixed:
                assert sidebar.guide_hints == (("Super+D", "Apps"),)
                assert isinstance(last, Gtk.Box)
                (legend,) = last.get_children()
                (row,) = legend.get_children()
                assert row.get_children()[-1].get_text() == "Alt+N"
                assert legend.get_margin_start() == legend.get_margin_end()
                padding = legend.get_style_context().get_padding(legend.get_state_flags())
                assert padding.left == padding.right
            else:
                assert last == sidebar.sections["Active"]
                if sidebar.handle is not None:
                    assert sidebar.handle.get_mapped()
                    exercise_floating_toggle_row(sidebar)
                    sidebar.handle.clicked()
                    assert not sidebar.expanded
        finally:
            window.destroy()


def exercise_sections() -> None:
    sections = shell.sections
    pinned, active, working, snoozed = sections.values()
    home, saved = shell.catalogue.tasks
    visible = shell.rail.get_visible_child()
    with (
        patch.object(shell.catalogue, "save", side_effect=OSError("Disk full")),
        patch.object(shell.notifications, "error") as report,
    ):
        shell.toggle()
        assert shell.rail.get_visible_child() is visible
        report.assert_called_once_with("Could not save sidebar preference", "Disk full")
        assert not shell.edit_workspace(saved, "pin") and not saved.pinned
        report.assert_called_with("Could not update workspace", "Disk full")
        assert not shell.edit_workspace(home, "snooze")
        assert shell.current is home and home.status == "active"
        focused = next(w for w in sway.query("get_workspaces") if w["focused"])
        assert focused["name"] == sway.workspace(home)
        assert shell.catalogue.tasks == [home, saved]
    with patch.object(shell, "spawn") as spawn:
        shell.open(saved)
        assert shell.current is saved
        shell.action("back")
        assert shell.current is home
        spawn.assert_not_called()
    assert [name for name, group in sections.items() if group.get_visible()] == ["Active"]
    assert [name for name, group in sections.items() if group.header.get_active()] == ["Active"]
    assert len(active.rows.get_children()) == 1
    top = active.get_allocation().y
    assert top == chrome.LIP, "The top bar should wrap over the first section"
    actions = active.members[sway.workspace(saved)].actions
    pin, snooze, separator, close = actions.menu.get_children()
    assert isinstance(separator, Gtk.SeparatorMenuItem)
    assert close.get_style_context().has_class("destructive")
    with patch.object(shell, "close_workspace") as confirm:
        close.activate()
        confirm.assert_called_once_with(saved, confirm=True)
    assert pin.get_accessible().get_name() == "Pin"
    snooze.activate()
    assert shell.current is home and shell.previous() is None
    assert active.get_visible() and not active.rows.get_children()
    assert snoozed.get_visible() and not snoozed.header.get_active()
    snoozed.header.clicked()
    pump(lambda: snoozed.fold.value == 1, "Snoozed did not open")
    assert snoozed.get_allocation().y > 650
    wake = snoozed.members[sway.workspace(saved)].actions.menu.get_children()[1]
    assert wake.get_accessible().get_name() == "Wake"
    shell.change(saved, "attention", "Confirm")
    assert not snoozed.get_visible() and active.header.get_active()
    dismiss = active.members[sway.workspace(saved)].actions.menu.get_children()[1]
    assert dismiss.get_accessible().get_name() == "Dismiss attention"
    dismiss.activate()
    assert not saved.attention
    shell.change(saved, "working")
    assert working.get_visible() and not working.header.get_active()
    working.header.clicked()
    shell.change(saved, "title", "Renamed")
    assert working.header.get_active(), "Task update folded the section"
    pump(lambda: bool(shell.activity.clocks), "Visible working row lost its clock")
    clock = next(iter(shell.activity.clocks))
    shell.sidebar()
    assert clock in shell.activity.clocks, "An unchanged row restarted its timer"
    pump(lambda: clock.get_text() != "0s", "Working time did not advance")

    def check_timer_column() -> None:
        offset = clock.translate_coordinates(working.count, 0, 0)
        assert offset is not None
        center = offset[0] + clock.get_allocated_width() / 2
        assert abs(center - working.count.get_allocated_width() / 2) <= 0.5

    check_timer_column()
    short_width = clock.get_allocated_width()
    saved.run = Timer(time.monotonic() - 3660, int(time.time()) - 3660)
    pump(lambda: clock.get_allocated_width() > short_width, "Hour timer did not expand")
    check_timer_column()
    assert shell.activity.deadline == saved.run.monotonic + 3720
    shell.change(saved, "pin")
    assert not working.get_visible() and pinned.get_visible() and not pinned.header.get_active()
    pump(
        lambda: pinned.get_allocation().y == top < active.get_allocation().y,
        "Pinned did not appear above Active",
    )
    (bar,) = shell.bars.views.values()
    assert pinned.header.get_allocated_height() == bar.window.get_allocated_height()
    check_section_join(active, stacked=True)
    # Pinning the current workspace leaves a row even with Pinned folded.
    shell.change(home, "pin")
    check_section_join(active, stacked=False)
    shell.change(home, "pin")
    shell.change(saved, "pin")
    shell.change(saved, "idle")
    assert not pinned.get_visible()
    assert shell.activity.timer is None
    pump(lambda: active.get_allocation().y == top, "Empty Pinned left a gap")
    # Docked sections have independent two-row viewports. The count still
    # includes every workspace, and the last one must be reachable.
    for action in ("working", "snooze"):
        for i in range(5):
            task = Task(uid(), str(i), saved.project, saved.cwd, ["kitty"])
            task.update(action)
            shell.catalogue.tasks.append(task)
    shell.sidebar()
    for section in (working, snoozed):
        assert section.count.get_text() == "05"
        view = section.scroll.get_vadjustment()
        rows = section.rows.get_children()
        pump(
            lambda: view.get_upper() > view.get_page_size() == sum(
                row.get_allocated_height() for row in rows[:2]
            ),
            "Docked section did not stop after two rows",
        )
        assert view.get_value() == 0
        view.set_value(view.get_upper())
        last = rows[-1].get_allocation()
        assert last.y + last.height == view.get_value() + view.get_page_size()
    # Fold only the viewport, even if the full list is much taller. Switching
    # direction mid-flight must not snap back to a fully open or closed list.
    height = working.scroll.get_allocated_height()
    working.header.clicked()
    pump(lambda: 1 < working.scroll.get_allocated_height() < height, "Working snapped shut")
    midway = working.fold.value
    working.header.clicked()
    assert 0 < midway == working.fold.value < 1
    pump(lambda: working.fold.value == 1, "Reversed fold did not finish")
    assert working.scroll.get_allocated_height() == height
    with patch.dict(shell.catalogue.appearance, motion=False):
        working.header.clicked()
        assert not working.scroll.get_visible() and working.fold.tick is None
        check_section_join(snoozed, stacked=True)
        working.header.clicked()
        assert working.scroll.get_visible() and working.fold.tick is None
        check_section_join(snoozed, stacked=False)
    del shell.catalogue.tasks[2:]
    shell.sidebar()
    assert not working.get_visible() and not snoozed.get_visible()
    for i in range(40):
        shell.catalogue.tasks.append(Task(uid(), str(i), saved.project, saved.cwd, ["kitty"]))
    shell.sidebar()
    shell.catalogue.tasks[1].update("complete")
    shell.action("workspaces")
    guide = shell.guide
    assert guide and isinstance(guide.page, Gtk.Box)
    footer = guide.page.get_children()[-1]
    assert isinstance(footer, Gtk.Box)
    (legend,) = footer.get_children()
    assert isinstance(legend, Gtk.Box)
    for row, (shortcut, _) in zip(legend.get_children(), shell.keys.legend(), strict=True):
        assert isinstance(row, Gtk.Box)
        label = row.get_children()[-1]
        assert isinstance(label, Gtk.Label) and label.get_text() == shortcut
    heading = guide.window.heading
    pump(lambda: heading.get_allocated_width() == 1440 - rail.WIDTH, "Guide did not cover the bar")
    assert heading.get_allocated_height() == bar.window.get_allocated_height()
    state, name, *_, number = heading.get_children()
    assert isinstance(state, Gtk.Box) and not state.get_children() and state.get_size_request()[0] == 14
    assert isinstance(name, Gtk.Label) and name.get_text() == home.title
    assert isinstance(number, Gtk.Label) and number.get_text() == "1"
    position = number.translate_coordinates(guide.window, 0, 0)
    assert position and 1440 - 40 < position[0] < 1440
    guide.browse(1)
    state, name, *_, number = heading.get_children()
    assert isinstance(state, Gtk.Box) and isinstance(state.get_children()[0], StatusIcon)
    assert isinstance(name, Gtk.Label) and name.get_text() == saved.title
    assert isinstance(number, Gtk.Label) and number.get_text() == "2"
    guide.close()
    assert not heading.get_mapped()
    # Use as much of the normal inset as will fit above and below all nine rows.
    monitor = shell.window.get_display().get_monitor(0)
    assert monitor
    original = monitor.get_geometry()
    try:
        for height, inset in ((820, 10), (540, 7), (500, 5)):
            sway.command(f"output HEADLESS-1 mode {original.width}x{height}")
            pump(lambda: monitor.get_geometry().height == height, "Guide output did not resize")
            shell.action("workspaces")
            guide = shell.guide
            assert guide and len(guide.badges) == 9
            frame = guide.badges[-1].get_parent()
            assert frame
            pump(lambda: frame.get_allocated_height() > 1, "Guide rows were not allocated")
            normal = active.rows.get_children()[8].get_allocated_height()
            assert frame.get_allocated_height() == normal - 2 * (10 - inset)
            assert guide.badges[-1].digit.get_margin_bottom() == inset
            bottom = frame.translate_coordinates(guide.window, 0, frame.get_allocated_height())
            assert bottom and bottom[1] <= height
            guide.close()
        # At 500px four headers leave room for titles alone. Keep digit 9 on screen.
        mixed = [Task(uid(), str(i), saved.project, saved.cwd, ["kitty"]) for i in range(8)]
        mixed.insert(1, shell.current)
        mixed[0].update("pin")
        mixed[-2].update("working")
        mixed[-1].update("snooze")
        with patch.object(shell.catalogue, "tasks", mixed):
            shell.action("workspaces")
            guide = shell.guide
            assert guide and len(guide.badges) == 9
            last_badge = guide.badges[-1]
            pump(lambda: last_badge.get_mapped(), "Last guide number did not map")
            bottom = last_badge.translate_coordinates(guide.window, 0, last_badge.get_allocated_height())
            assert bottom and 0 < bottom[1] <= 500
            guide.close()
    finally:
        sway.command(f"output HEADLESS-1 mode {original.width}x{original.height}")
        pump(lambda: monitor.get_geometry().height == original.height, "Output did not recover")
    adjustment = active.scroll.get_vadjustment()
    pump(
        lambda: adjustment.get_upper() > adjustment.get_page_size() > 100,
        "Long task list did not scroll",
    )
    adjustment.set_value(adjustment.get_upper())
    last = active.rows.get_children()[-1].get_allocation()
    assert last.y + last.height <= adjustment.get_value() + adjustment.get_page_size()
    active.header.clicked()
    pump(lambda: not active.scroll.get_visible(), "Active did not fold")
    assert active.fold.tick is None
    hold("g", "0", "Escape")
    with patch.object(shell, "open") as opened:
        keys(
            "-M",
            "logo",
            "-P",
            "g",
            "-s",
            "160",
            "-k",
            "0",
            "-s",
            "250",
            "-k",
            "2",
            "-s",
            "150",
            "-p",
            "g",
            "-m",
            "logo",
        )
        pump(lambda: opened.called, "Could not select a workspace on page two")
        opened.assert_called_once_with(shell.catalogue.tasks[10])
    with patch.object(shell, "open") as opened:
        hold("")
        opened.assert_not_called()
        hold("", "Up")
        opened.assert_called_once_with(shell.catalogue.tasks[-1])
        opened.reset_mock()
        hold("", "Down", "Escape")
        opened.assert_not_called()
        keys("-M", "logo", "-k", "Down", "-m", "logo")
        opened.assert_called_once_with(shell.catalogue.tasks[1])
        opened.reset_mock()
        with patch.object(shell.desktops, "action", wraps=shell.action) as actions:
            keys("-M", "logo", "-m", "logo", "-s", "400")
            keys("-M", "logo", "-k", "x", "-s", "450", "-m", "logo")
            assert all(call.args[0] != "super-hold" for call in actions.call_args_list)
        assert shell.guide is None
        opened.assert_not_called()
    del shell.catalogue.tasks[2:]
    shell.sidebar()
    assert not active.header.get_active()
    active.header.clicked()
    print("Sidebar defaults, grouping, disclosure and overflow passed")


def check_guide_shade(window: GuideSurface) -> None:
    pump(lambda: window.overlay.get_opacity() == 1, "Guide did not finish fading in")
    surface = cairo.ImageSurface(
        cairo.FORMAT_A8, window.get_allocated_width(), window.get_allocated_height()
    )
    window.draw(cairo.Context(surface))
    surface.flush()
    pixels = surface.get_data()
    stride = surface.get_stride()
    if not window.panes:
        y = window.get_allocated_height() // 2
        assert not any(pixels[y * stride + rail.WIDTH : (y + 1) * stride])
        return

    left, right = window.panes
    node = next(n for n in sway.windows(sway.query("get_tree")) if n["id"] == right.window)
    frame, client = node["rect"], node["window_rect"]
    # Keep the icon centered on the client even as the shade reaches the frame.
    assert right.left == frame["x"] + client["x"] and right.top == frame["y"] + client["y"]
    x, y = right.left + 10, right.top + 10
    top = frame["y"] - node["deco_rect"]["height"]
    row = pixels[y * stride : (y + 1) * stride]
    shade = row[x]
    assert 0 < shade == row[max(rail.WIDTH, left.left) + 10] < 255
    assert pixels[top * stride + x] == pixels[(right.top - 1) * stride + x] == shade
    assert row[right.left - 1] == shade
    if node["type"] == "floating_con":
        assert left.left < right.left < left.right
        assert window.get_allocated_width() == 1440 < (right.left + right.right) // 2
    else:
        assert left.left < rail.WIDTH and row[left.left] == 255
        assert window.shade.contains_point(left.left - 1, y)
        assert not window.shade.contains_point(left.left - 2, y)
        assert not pixels[(top - 1) * stride + x]
        assert pixels[right.bottom * stride + x] == row[left.right] == row[right.right] == shade
        assert not any(row[left.right + 1 : right.left - 1])


def hold(key: str, *sequence: str) -> None:
    args = ["-M", "logo"]
    if key:
        args.extend(["-P", key])
    args.extend(["-s", "300" if key else "600"])
    for stroke in sequence:
        args.extend(["-k", stroke, "-s", "110"])
    if key:
        args.extend(["-p", key])
    args.extend(["-m", "logo", "-s", "120"])
    with subprocess.Popen(["wtype", "-s", "100", *args]) as device:
        pump(lambda: shell.guide or device.poll() is not None, "Hold timed out")
        guide = shell.guide
        assert guide is not None
        if not sequence:
            pump(guide.window.has_toplevel_focus, "Held keys still go to the client")
            pump(lambda: all(b.get_allocated_width() > 1 for b in guide.badges), "Numbers never mapped")
            if not key:
                check_guide_shade(guide.window)
            icons = guide.window.icons.get_children()
            for image, pane in zip(icons, guide.window.panes, strict=True):
                assert isinstance(image, Gtk.Image)
                rect = image.get_allocation()
                assert image.translate_coordinates(guide.window, rect.width // 2, rect.height // 2) == (
                    (pane.left + pane.right) // 2,
                    (pane.top + pane.bottom) // 2,
                )
            for target, badge in zip(guide.targets, guide.badges):
                rect = badge.get_allocation()
                corner = (rect.x + rect.width, rect.y + rect.height)
                if isinstance(target, Pane):
                    assert corner == (target.right, target.bottom)
                elif isinstance(target, Tab) and target.anchor:
                    assert corner == (target.anchor[0] - 1, target.anchor[1] - 1)
                else:
                    row = badge.get_parent()
                    assert row is not None
                    # The fade must stop above the one-pixel separator.
                    assert badge.translate_coordinates(row, rect.width, rect.height) == (
                        row.get_allocated_width(),
                        row.get_allocated_height() - 1,
                    )
        pump(lambda: device.poll() is not None, "Guide keys timed out")
        assert device.wait() == 0
    pump(lambda: shell.guide is None, "Guide remained after release")


def scroll_down(widget: Gtk.Widget) -> None:
    window = widget.get_window()
    pointer = widget.get_display().get_default_seat().get_pointer()
    assert window and pointer
    wheel = Gdk.Event.new(Gdk.EventType.SCROLL)
    wheel.scroll.window = window
    wheel.scroll.direction = Gdk.ScrollDirection.DOWN
    wheel.set_device(pointer)
    widget.event(wheel)


@contextmanager
def no_focus_change() -> Iterator[None]:
    # A tick on each side catches even a focus-and-restore in one IPC turn.
    before = sway.focus_path(sway.query("get_tree"))[-1]["id"]
    with subprocess.Popen(
        ["swaymsg", "-r", "-m", "-t", "subscribe", '["workspace","window","tick"]'],
        stdout=subprocess.PIPE,
    ) as events:
        assert events.stdout
        try:
            assert json.loads(events.stdout.readline())["first"]
            yield
            subprocess.run(["swaymsg", "-q", "-t", "send_tick", "done"], check=True)
            for line in events.stdout:
                event = json.loads(line)
                if event.get("payload") == "done":
                    break
                assert event.get("change") not in ("focus", "move"), event
            else:
                raise AssertionError("Lost event subscription")
            assert sway.focus_path(sway.query("get_tree"))[-1]["id"] == before
        finally:
            events.terminate()


class Native:
    def __init__(self, task: Task) -> None:
        self.task = task
        self.env = dict(
            os.environ, ATOWM_SOCKET=shell.control.path, ATOWM_TOKEN=shell.control.owners[task.id]
        )

    def start(self, *args: str) -> concurrent.futures.Future[subprocess.CompletedProcess[bytes]]:
        return shell.pool.submit(
            lambda: subprocess.run(["atowm", *args], env=self.env, capture_output=True, timeout=20)
        )

    def finish(
        self,
        future: concurrent.futures.Future[subprocess.CompletedProcess[bytes]],
        *,
        reject: bool = False,
    ) -> bytes:
        pump(future.done, "Native request hung", timeout=18)
        result = future.result()
        assert bool(result.returncode) == reject, (result.args, result.stderr, result.stdout)
        return result.stderr if reject else result.stdout

    def run(self, *args: str, reject: bool = False) -> bytes:
        return self.finish(self.start(*args), reject=reject)

    def windows(self) -> dict[int, sway.Node]:
        return {w["id"]: w for w in sway.windows(sway.subtree(self.task))}

    def group(self, ident: int) -> sway.Node:
        return next(
            n
            for n in sway.nodes(sway.subtree(self.task))
            if ident in [w["id"] for w in n.get("nodes", [])]
        )

    def placed(self, data: bytes) -> int:
        result = json.loads(data)
        ident = int(result["window"])
        assert self.windows()[ident]["pid"] == result["pid"]
        return ident

    def close(self, ident: int) -> None:
        self.run("wm", str(ident), "kill")
        pump(lambda: ident not in self.windows(), "Placed client did not exit")


def exercise_cooperative_close() -> None:
    home = shell.current
    task = shell.catalogue.add_home()
    shell.open(task)
    # The controller releases its own lock in the exit trap, before Kitty exits.
    controller = """
        atowmctl lock || exit 1
        trap 'atowmctl unlock && touch close-unlocked' EXIT
        read -r && atowm close finish
    """
    shell.spawn(task, ["kitty", "-o", "confirm_os_window_close=-1", "bash", "-c", controller])
    pump(lambda: task.id in shell.control.owners and sway.windows(sway.subtree(task)), "No controller")
    token = shell.control.owners[task.id]
    client = Native(task)
    run = client.run
    owner, = client.windows()
    log = Path(task.cwd) / "close-probe"
    shell.spawn(task, ["placement-probe", str(log), "save"])
    pump(lambda: len(client.windows()) == 2, "Missing editor")
    editor, = client.windows().keys() - {owner}
    pending = shell.spawn(task, ["sleep", "60"])
    shell.open(home)

    run("close", "begin")
    pump(lambda: len(client.windows()) == 3, "Save dialog did not appear")
    dialog, = client.windows().keys() - {owner, editor}
    status = json.loads(run("close", "status"))
    assert not status["ready"] and status["pending"] == [{"pid": pending, "app": "sleep"}]
    peers = {w["id"]: w for w in status["remaining"]}
    assert set(peers) == {editor, dialog} and peers[editor]["close_requested"]
    assert peers[dialog]["title"] == "Save changes?" and not peers[dialog]["close_requested"]
    assert b"remain" in run("close", "finish", reject=True)
    assert b"closing" in run("tab", "--anchor", str(owner), "kitty", reject=True)
    run("key", str(dialog), "Return")
    pump(lambda: "keyboard key" in log.read_text(), "Could not answer the background dialog")

    # Cancel clears Sway's marker. A fresh request can reach the same editor,
    # but force cannot disconnect it while its dialog is on another workspace.
    run("close", "cancel")
    assert not client.windows()[editor]["atowm_close_id"]
    sway.command(f"[con_id={dialog}] move container to workspace {sway.workspace(home)}")
    assert b"outside" in run("close", "--force", reject=True)
    run("close", "begin")
    pump(lambda: len(client.windows()) == 3, "Second close did not ask the editor again")
    assert log.read_text().count("close requested") == 2
    sway.command(f"[con_id={dialog}] move container to workspace {sway.workspace(task)}")
    run("close", "finish", "--force")
    assert pending not in shell.pending and client.windows().keys() == {owner}
    assert json.loads(run("close", "status"))["state"] == "armed"

    # An armed close survives unlock until a new claim. An unarmed one ends immediately.
    shell.control.unlock(task)
    assert task.id in shell.closing
    shell.control.lock(task, token)
    assert task.id not in shell.closing
    shell.control.prepare({"op": "close", "action": "begin", "token": token})
    shell.control.unlock(task)
    assert task.id not in shell.closing
    shell.control.lock(task, token)

    run("close", "begin")
    # The controller can finish while the sidebar's close confirmation owns the keyboard.
    shell.close_workspace(task, confirm=True)
    assert isinstance(shell.prompt, ConfirmClose) and shell.prompt.task is task
    run("key", str(owner), "Return")
    pump(lambda: task not in shell.catalogue.tasks, "Owner exit did not remove the workspace")
    pump(lambda: shell.prompt is None, "Closed workspace kept the keyboard in its confirmation")
    assert (Path(task.cwd) / "close-unlocked").exists()
    assert shell.current is home and task not in Catalogue(environment.state).tasks
    print("Cooperative close, save dialog, pending launch and scoped force passed")


def exercise_layout(client: Native, anchor: int, tab: int, pane: int, foreign: int) -> None:
    run, group = client.run, client.group
    a, b, c = map(str, (anchor, tab, pane))
    run("swap", a, str(foreign), reject=True)
    run("place", a, "tab", str(foreign), reject=True)
    run("place", str(foreign), "right", a, reject=True)
    run("resize", str(foreign), "40", reject=True)

    # A cross-group swap preserves which slot in the outer strip is selected.
    run("swap", b, c)
    assert group(tab)["id"] == group(anchor)["id"]
    assert group(pane)["focus"][0] == group(anchor)["id"]
    run("swap", b, c)
    run("place", c, "right", b)
    assert [w["id"] for w in group(tab)["nodes"]] == [tab, pane]
    assert group(tab)["layout"] == "splith"
    run("place", c, "tab", b)
    assert group(pane)["layout"] == "tabbed" and group(pane)["focus"][0] == tab
    run("place", c, "below", a)
    run("resize", c, "30")
    heights = [w["rect"]["height"] + w["deco_rect"]["height"] for w in group(pane)["nodes"]]
    assert abs(heights[1] - sum(heights) * 0.30) <= 1, heights
    shape = sway.subtree(client.task)
    run("place", c, "below", a)
    run("resize", c, "30")
    run("resize", c, "1", reject=True)
    run("resize", b, "50", reject=True)
    assert sway.subtree(client.task) == shape

    # Moving the last child out removes its empty wrapper.
    empty = group(tab)["id"]
    run("place", b, "left", a)
    assert empty not in [n["id"] for n in sway.nodes(sway.subtree(client.task))]
    assert [w["id"] for w in group(tab)["nodes"]] == [tab, anchor]
    run("place", b, "tab", a)
    assert group(tab)["focus"][0] == anchor
    run("place", c, "below", a)
    run("swap", a, c)
    assert group(pane)["nodes"][0]["id"] == pane


def placement_sockets() -> set[Path]:
    return set(environment.runtime.glob("atowm-" + "?" * 32 + "*"))


def exercise_placement(task: Task, *, visible: bool) -> None:
    client = Native(task)
    run, windows, group = client.run, client.windows, client.group
    cwd = Path(task.cwd)
    initial = placement_sockets()
    original = windows()
    anchor = next(iter(original))
    target = str(anchor)
    foreign = sway.focus_path(sway.query("get_tree"))[-1]["id"]
    assert not sway.focus_path(sway.subtree(task))
    at = ("tab", "--anchor", target)
    probe = "placement-probe"
    with no_focus_change():
        run("tab", "--anchor", str(foreign), "--", "kitty", reject=True)
        run("tab", "kitty", reject=True)
        before = [n["id"] for n in sway.nodes(sway.subtree(task))]
        run(*at, "--", probe, "floating-log", "floating", reject=True)
        assert "requested activation" in (cwd / "floating-log").read_text()
        if not visible:
            error = run(*at, "--", "xmessage", "X11 only", reject=True)
            assert json.loads(error)["outcome"] == "not_placed"
        assert [n["id"] for n in sway.nodes(sway.subtree(task))] == before

        if visible:
            # A helper disconnects, then a detached child maps a startup dialog
            # before the tiled window. Its grant lasts until it disconnects.
            launch = (
                'echo "$ATOWM_TOKEN" > fork-token; echo $$ > leader; '
                "placement-probe helper-log connect || exit 1; "
                'setsid bash -c "sleep .2; exec placement-probe startup-log startup" & exit 0'
            )
            main = client.placed(run(*at, "--fork", "--wait-for-tiled", "--", "bash", "-c", launch))
            assert windows()[main]["pid"] != int((cwd / "leader").read_text())
            grant = (cwd / "fork-token").read_text().strip()
            assert shell.control.grants[grant] is task and grant != client.env["ATOWM_TOKEN"]
            (dialog,) = windows().keys() - original.keys() - {main}
            assert dialog in [w["id"] for w in sway.subtree(task)["floating_nodes"]]
            assert group(main)["layout"] == "tabbed"
            client.close(main)
            pump(
                lambda: grant not in shell.control.grants and windows().keys() == original.keys(),
                "Leaked detached client",
            )
            assert not any(
                k in (cwd / "startup-log").read_text()
                for k in ("activated", "wl_keyboard enter", "HEADLESS-1")
            )

            log = cwd / "probe-events"
            args = ("split", "--anchor", target, "horizontal", "--", probe, log.name, "fullscreen")
            first = client.placed(run(*args))
            pump(lambda: len(windows()) == len(original) + 3, "Lost second toplevel or dialog")
            pump(lambda: "surface enter HEADLESS-2" in log.read_text(), "No output enter")
            assert "requested activation" in log.read_text()
            assert not any(
                key in log.read_text()
                for key in ("HEADLESS-1", "activated", "fullscreen", "wl_keyboard enter", "privileged")
            )
            client.close(first)
            pump(lambda: windows().keys() == original.keys(), "Probe left a window behind")

        # A terminal's child must inherit the scoped display and a non-owner token.
        child = (
            'test -z "${DISPLAY+x}${XAUTHORITY+x}${WAYLAND_SOCKET+x}" || exit 1; '
            'atowm windows 2> child-error; grep -q "Controller lock required" child-error || exit 1; '
            "placement-probe child-log parallel; exec bash --norc"
        )
        inherited = {**shell.environment.applications, "DISPLAY": ":99", "XAUTHORITY": "/invalid"}
        with patch.object(shell, "environment", replace(shell.environment, applications=inherited)):
            tab = client.placed(run(*at, "--", "kitty", "bash", "-c", child))
        pump(lambda: len(windows()) == len(original) + 2, "Child mapped outside the task")
        (child_id,) = windows().keys() - original.keys() - {tab}
        child_log = (cwd / "child-log").read_text()
        assert not any(
            k in child_log for k in ("activated", "wl_keyboard enter", "privileged", "HEADLESS-1")
        )
        client.close(child_id)
        assert group(tab)["layout"] == "tabbed" and group(tab)["focus"][0] == anchor
        pane = client.placed(run("split", "--anchor", target, "vertical", "--", "kitty"))
        assert group(pane)["layout"] == "splitv"
        assert group(tab)["focus"][0] == group(pane)["id"]
        assert windows()[anchor]["visible"] == visible and not windows()[tab]["visible"]
        exercise_layout(client, anchor, tab, pane, foreign)
        client.close(pane)

        gate = cwd / "release-client"
        delayed = (
            "bash",
            "-c",
            "until test -e release-client; do sleep .02; done; exec placement-probe delayed-log",
        )
        slow = client.start("tab", "--anchor", str(tab), "--", *delayed)
        pump(lambda: shell.launching(task), "No reservation")
        run("tab", "--anchor", str(tab), "kitty", reject=True)
        fast = client.placed(run(*at, "--", probe, "fast-log"))
        assert group(fast)["id"] == group(anchor)["id"]
        client.close(fast)
        client.close(tab)
        gate.touch()
        client.finish(slow, reject=True)
        pump(lambda: not shell.launching(task), "Stale reservation")
        assert windows().keys() == original.keys()
        gate.unlink()
        if not visible:
            pending = client.start(*at, "--wait-for-tiled", "--", probe, "cancel-log", "floating")
            pump(lambda: len(windows()) > len(original), "Missing startup dialog")
            assert shell.launching(task) and not pending.done()
            run("unlock")
            client.finish(pending, reject=True)
            run("lock")
            pump(lambda: not shell.launching(task), "Unlock leaked a reservation")
            assert windows().keys() == original.keys()

    if visible:
        # A user focus change during startup must survive the map.
        slow = client.start("split", "--anchor", target, "horizontal", "--", *delayed)
        pump(lambda: shell.launching(task), "Missing delayed launch")
        sway.command(f"[con_id={anchor}] focus")
        pump(lambda: shell.current is task, "User focus did not reach anchor")
        with no_focus_change():
            gate.touch()
            new = client.placed(client.finish(slow))
            run("place", str(new), "above", target, reject=True)
            assert windows()[anchor]["focused"]
            assert "activated" not in (cwd / "delayed-log").read_text()
            client.close(new)
        gate.unlink()
        sway.command(f"[con_id={foreign}] focus")
        pump(lambda: shell.current is not task, "User focus did not return")
    pump(lambda: placement_sockets() <= initial, "Placement left private sockets behind")


def exercise_gestures(task: Task) -> None:
    client = Native(task)
    anchor = str(next(iter(client.windows())))
    for mode, wheel, unit in (("v5", "axis_discrete", 1), ("modern", "axis_value120", 120)):
        log = Path(task.cwd) / f"input-{mode}"
        ident = client.placed(
            client.run("tab", "--anchor", anchor, "--", "placement-probe", str(log), mode)
        )
        target = str(ident)
        client.run("drag", target, "10", "20", "160", "50", reject=True)
        client.run("drag", target, "10", "20", "10", "20", reject=True)
        if mode == "modern":
            client.run("drag", target, "10", "20", "110", "20", reject=True)
        client.run("click", target, "10", "20", "--button", "right", "--double")
        if mode == "modern":
            pump(lambda: "popup " in log.read_text(), "No reply to background popup grab")
            assert "popup dismissed" in log.read_text(), log.read_text()
        client.run("drag", target, "10", "20", "13", "23", "--button", "middle")
        client.run("scroll", target, "10", "20", "up", "2")
        client.run("scroll", target, "10", "20", "right")
        pump(lambda: log.read_text().count("wl_pointer leave") >= 4, "Missing pointer events")
        events = [
            line.removeprefix("wl_pointer ")
            for line in log.read_text().splitlines()
            if line.startswith("wl_pointer ") and line != "wl_pointer frame"
        ]
        assert events == [
            "enter",
            "button 273 1",
            "button 273 0",
            "button 273 1",
            "button 273 0",
            "leave",
            "enter",
            "button 274 1",
            "motion 11 21",
            "motion 12 22",
            "motion 13 23",
            "button 274 0",
            "leave",
            "enter",
            "axis_source",
            f"{wheel} 0 {-2 * unit}",
            "axis 0 -30",
            "leave",
            "enter",
            "axis_source",
            f"{wheel} 1 {unit}",
            "axis 1 15",
            "leave",
        ], events
        client.close(ident)


def exercise_task_menu(workspace: rail.Row) -> None:
    trigger = workspace.actions

    def settled() -> bool:
        # New insets apply before GTK moves the trigger, and the menu opens where it was clicked.
        right = trigger.translate_coordinates(workspace.get_toplevel(), trigger.get_allocated_width(), 0)
        return right is not None and right[0] + trigger.offset == rail.WIDTH

    pump(settled, "Task menu button did not settle")
    center = trigger.translate_coordinates(
        workspace.get_toplevel(), trigger.get_allocated_width() // 2, trigger.get_allocated_height() // 2
    )
    assert center is not None
    x, y = center
    sway.command(f"seat seat0 cursor set {x} {y}")
    pump(lambda: trigger.get_state_flags() & Gtk.StateFlags.PRELIGHT, "No task action hover")
    sway.command("seat seat0 cursor press button1")
    sway.command("seat seat0 cursor release button1")
    # Reading trigger.menu would build it, so wait for the click to do that.
    pump(lambda: (popup := trigger.get_popup()) and popup.get_mapped(), "Task menu did not open")
    window = trigger.menu.get_window()
    assert window is not None
    pump(lambda: window.get_origin()[1] == rail.WIDTH, "Task menu covered the sidebar")
    _, _, top = window.get_origin()
    assert top <= y < top + trigger.menu.get_allocated_height()
    assert trigger.get_state_flags() & Gtk.StateFlags.CHECKED
    for item in trigger.menu.get_children():
        if isinstance(item, Gtk.SeparatorMenuItem):
            continue
        assert isinstance(item, Gtk.MenuItem)
        row = item.get_child()
        assert isinstance(row, Gtk.Box)
        icon, caption = row.get_children()
        assert icon.get_style_context().get_color(icon.get_state_flags()) == (
            caption.get_style_context().get_color(caption.get_state_flags())
        )
    trigger.hide()
    pump(lambda: not trigger.get_active() and not trigger.menu.get_mapped(), "Task menu stayed active")
    trigger.show()


def exercise_background(task: Task, visible: Task) -> None:
    with input_devices():
        exercise_task_menu(shell.sections[task.section].members[sway.workspace(task)])
        run = Native(task).run
        window, second = sway.windows(sway.subtree(task))
        target = str(second["id"])
        focused = next(w for w in (window, second) if w["focused"])
        run("key", str(focused["id"]), "Return", reject=True)
        run("drag", str(focused["id"]), "1", "1", "10", "10", reject=True)
        run("scroll", str(focused["id"]), "1", "1", "up", reject=True)
        shell.open(visible)
        pump(lambda: not sway.focus_path(sway.subtree(task)), "Workspace still focused")
        focus = sway.focus_path(sway.query("get_tree"))[-1]["id"]
        run("key", str(focus), "Return", reject=True)
        run("capture", str(focus), reject=True)
        run("scroll", str(focus), "10", "20", "up", reject=True)
        run("key", target, "bad;focus", reject=True)
        run("key", target, "r", "NotAKeysym", reject=True)
        run("wm", target, "focus", reject=True)
        run("click", target, "99999", "0", reject=True)
        first = run("capture", target)
        assert first.startswith(b"\x89PNG")
        run("type", target, "--", "--discard")
        run("key", target, "Ctrl+u")
        run("type", target, "echo Background > proof")
        run("key", target, "Return")
        proof = Path(task.cwd) / "proof"
        pump(lambda: written(proof), "No text from hidden terminal")
        assert proof.read_text().strip() == "Background"
        assert run("capture", target) != first
        run(
            "type",
            target,
            r"stty raw -echo; printf '\033[?1000h\033[?1006h'; touch ready; "
            r"read -r -t 4 -d m event; printf '\033[?1000l\033[?1006l'; stty sane; "
            'echo "$event" > mouse',
        )
        run("key", target, "Return")
        pump((Path(task.cwd) / "ready").exists, "Mouse reporting did not start")
        run("click", target, "40", "40")
        mouse = Path(task.cwd) / "mouse"
        pump(lambda: mouse.exists() and mouse.stat().st_size > 0, "No pointer input")
        assert mouse.read_bytes().startswith(b"\x1b[<0;")
        run("wm", target, "layout tabbed")
        run("wm", target, "layout toggle split")
        assert sway.focus_path(sway.query("get_tree"))[-1]["id"] == focus
        assert shell.current is visible
        log = Path(task.cwd) / "foreground-events"
        with subprocess.Popen(["placement-probe", str(log), "popup"]) as sentinel:
            try:
                pump(
                    lambda: log.exists() and "activated" in log.read_text(), "Missing foreground client"
                )
                rect = sway.focus_path(sway.query("get_tree"))[-1]["rect"]
                # The probe draws a 160x120 buffer at the top left of its tile.
                pump(lambda: "surface enter" in log.read_text(), "No foreground output")
                x, y = rect["x"] + 65, rect["y"] + 75
                sway.command(f"seat seat0 cursor set {x} {y}")
                pump(lambda: "wl_pointer enter" in log.read_text(), "No pointer focus")
                before = log.read_text()
                exercise_gestures(task)
                exercise_placement(task, visible=False)
                changes = log.read_text()[len(before) :]
                assert "wl_pointer" not in changes and "wl_keyboard leave" not in changes, changes
                # A background menu must not intercept real seat input or prevent a real grab.
                sway.command(f"seat seat0 cursor set {x + 5} {y}")
                keys("-k", "a")
                pump(lambda: "keyboard key" in log.read_text()[len(before) :], "Keyboard grab leaked")
                pump(lambda: "wl_pointer motion" in log.read_text()[len(before) :], "Pointer grab leaked")
                sway.command("seat seat0 cursor press button3")
                sway.command("seat seat0 cursor release button3")
                pump(lambda: "popup configured" in log.read_text(), "Real popup grab denied")
            finally:
                sentinel.terminate()
        print("Native background keyboard, pointer, capture and workspace boundaries passed")
    shell.open(task)


def exercise() -> None:
    shell.catalogue.projects.append(os.environ["HOME"])
    shell.action("home")
    task = shell.current
    pump(lambda: sway.windows(sway.subtree(task)), "Missing background terminal")
    claim_control(task)
    # Successful launcher exit alone cannot claim an existing window. Let this
    # 12-second reservation expire while the scenarios below use another workspace.
    home = Native(task)
    (anchor,) = home.windows()
    sockets = placement_sockets()
    forked = home.start("tab", "--anchor", str(anchor), "--fork", "--", "true")
    project = Path.home() / "native"
    project.mkdir()
    shell.catalogue.projects.append(str(project))
    command = ["kitty", "bash", "--norc", "-c", "pwd > native-cwd; exec bash --norc"]
    shell.presets["Terminal"] = {"local": [{"localCommand": command}]}
    form = Create(shell)
    form.choose(str(project))
    pump(lambda: form.submit.get_sensitive(), "No valid directory")
    assert not form.title.get_text()
    keys("-k", "Return")
    pump(lambda: shell.current is not task, "Other task was not created")
    other = shell.current
    assert other is not None and other is not task
    assert other.title == "Terminal"

    def shortcut(key: str) -> None:
        subprocess.run(["wtype", "-s", "100", "-M", "logo", "-k", key, "-m", "logo"], check=True)

    def native() -> list[sway.Node]:
        return sway.windows(sway.subtree(other))

    pump(lambda: len(native()) == 1, "Native terminal did not launch")
    assert native()[0]["app_id"] == "kitty"
    pump(lambda: written(project / "native-cwd"), "Terminal started outside project")
    assert (project / "native-cwd").read_text().strip() == other.cwd == str(project)
    claim_control(other)
    shell.open(other)
    shortcut("backslash")
    pump(lambda: len(native()) == 2, "Missing native split")
    pump(lambda: all(w["deco_rect"]["height"] > 0 for w in native()), "Title bars did not map")
    assert all(w["border"] == "normal" and w["current_border_width"] == 1 for w in native())
    assert native()[0]["rect"]["x"] != native()[1]["rect"]["x"]
    left, right = native()
    # Let the Super guide cover part of the left client without resizing it.
    shell.toggle()
    pump(lambda: native()[0]["rect"]["x"] < rail.WIDTH, "Sidebar did not release the left pane")
    hold("")
    shell.toggle()
    pump(lambda: native()[0]["rect"] == left["rect"], "Sidebar did not restore the left pane")
    shortcut("h")
    pump(lambda: native()[0]["focused"], "Super+H did not focus left")
    shortcut("l")
    pump(lambda: native()[1]["focused"], "Super+L did not focus right")

    def tabs() -> list[sway.Node]:
        return [n for n in sway.nodes(sway.subtree(other)) if n["layout"] == "tabbed"]

    shortcut("t")
    pump(lambda: len(native()) == 3, "No title-bar tab")
    assert len(tabs()) == 1 and len(tabs()[0]["nodes"]) == 2
    assert native()[0]["rect"] == left["rect"] and native()[0]["visible"]
    assert tabs()[0]["nodes"][0]["id"] == right["id"]
    group_id = tabs()[0]["id"]
    assert len(panes(sway.query("get_tree"))) == 2
    fallback = application_icon("missing.example.application")
    assert (
        isinstance(fallback, Gio.ThemedIcon)
        and "application-x-executable-symbolic" in fallback.get_names()
    )
    hold("p")
    assert shell.guide is None
    hold("p", "Left", "Escape")
    assert native()[2]["focused"], "Browsing alone moved the real focus"
    hold("p", "Left", "Return")
    assert native()[0]["focused"], "Enter did not confirm the pane"
    hold("p", "9", "2")
    assert native()[2]["focused"], "An unused digit cancelled the selection"
    hold("p", "1")
    pump(lambda: native()[0]["focused"], "Number did not focus the first pane")
    hold("p", "2")
    pump(lambda: native()[2]["focused"], "Number did not focus the visible tab")
    hold("grave")
    assert tabs()[0]["nodes"][1]["focused"]
    hold("grave", "Right")
    assert tabs()[0]["nodes"][0]["focused"]
    hold("grave", "1")
    assert tabs()[0]["nodes"][0]["focused"]
    hold("grave", "2")
    assert tabs()[0]["nodes"][1]["focused"]
    shortcut("Right")
    pump(lambda: tabs()[0]["nodes"][0]["focused"], "Tab wraparound failed")
    shortcut("Left")
    pump(lambda: tabs()[0]["nodes"][1]["focused"], "Previous tab failed")
    shell.window_request(
        other,
        {"op": "tab", "command": ["bash", "-c", "sleep .3; exec kitty --title=delayed bash --norc"]},
    )
    sway.command(f"[con_id={left['id']}] focus")
    pump(lambda: len(tabs()[0]["nodes"]) == 3, "Slow client landed outside its tile")
    assert len(tabs()) == 1 and tabs()[0]["id"] == group_id
    assert native()[0]["rect"] == left["rect"]
    for index in (2, 1):
        sway.command(f"[con_id={tabs()[0]['nodes'][index]['id']}] focus")
        shell.action("close-tab")
        pump(lambda: len(native()) == index + 1, "Tab did not close")
    assert {n["id"] for n in native()} == {left["id"], right["id"]}
    sway.command(f"[con_id={right['id']}] focus")
    shell.action("close-tab")
    assert len(native()) == 2
    sway.command("split none")
    print("Local tabs, keyboard wraparound, delayed placement and closing passed")
    widths = [n["rect"]["width"] for n in native()]
    sway.command("resize shrink width 50 px")
    assert widths != [n["rect"]["width"] for n in native()]
    sway.command("floating toggle")
    assert len(sway.subtree(other)["floating_nodes"]) == 1
    floating = sway.subtree(other)["floating_nodes"][0]
    assert (floating["border"], floating["current_border_width"]) == ("normal", 1)
    # Leave the floating frame visible but its center beyond the output.
    sway.command("resize set width 480 px height 320 px, move absolute position 1250 px 240 px")
    hold("")
    sway.command("floating toggle")
    sway.command("layout tabbed")
    assert any(node["layout"] == "tabbed" for node in sway.nodes(sway.subtree(other)))
    sway.command("layout toggle split")
    exercise_background(other, task)
    expired = json.loads(home.finish(forked, reject=True))
    assert expired["outcome"] == "not_placed" and "Timed out" in expired["error"]
    pump(lambda: placement_sockets() <= sockets, "Expired placement left private sockets behind")
    assert home.windows().keys() == {anchor}
    assert len(native()) == 2
    subprocess.run(["wtype", "-s", "100", "-M", "logo", "-k", "n", "-m", "logo"], check=True)
    pump(lambda: shell.form and shell.form.transition.value > 0, "Modal did not open")
    assert shell.form is not None
    shell.form.close.clicked()
    pump(lambda: shell.form is None, "Interrupted dismissal failed")
    assert len(native()) == 2
    # Simulate slow initial layout. A mapped window can still be waiting
    # for its first frame, which must start at the closed pose.
    shell.create()
    opening = shell.form
    assert opening is not None
    frame_clock = opening.window.get_frame_clock()
    assert frame_clock is not None
    poses: list[float] = []
    handler = frame_clock.connect("after-paint", lambda *_: poses.append(opening.transition.value))
    time.sleep(0.21)
    pump(lambda: poses, "Modal did not paint")
    frame_clock.disconnect(handler)
    assert poses[0] == 0
    opening.dismiss()
    pump(lambda: shell.form is None, "Modal did not dismiss")
    shell.catalogue.appearance["motion"] = False
    shell.create()
    assert shell.form is not None
    assert shell.form.transition.value == 1 and shell.form.transition.tick is None
    shell.form.dismiss()
    assert shell.form is None
    Native(task).run("close")
    pump(lambda: task not in shell.catalogue.tasks, "Background workspace stayed open")
    assert shell.current is other and len(native()) == 2
    assert not shell.catalogue.history

    # Save a shell-specific resume command. No arguments go through a shell on replay.
    sway.command(f"[con_id={left['id']}] focus")
    keys(
        # The terminal may send another hangup while Bash is running its EXIT trap.
        """mkdir -p sub; cd sub; trap 'trap "" HUP; trap - EXIT; exec atowm remember """
        """--title "Resume test" -- kitty bash --norc -c "pwd > resume-cwd; exec bash --norc" """
        """</dev/null >hook.log 2>&1' HUP EXIT; touch ready""",
        "-k",
        "Return",
    )
    pump((project / "sub" / "ready").exists, "Exit hook was not installed")
    keys("-M", "logo", "-M", "shift", "-k", "q", "-m", "shift", "-m", "logo")
    pump(lambda: isinstance(shell.prompt, ConfirmClose), "Missing workspace close confirmation")
    dialog = shell.prompt
    assert isinstance(dialog, ConfirmClose)
    assert dialog.window.get_focus() == dialog.cancel
    buttons = dialog.confirm.get_parent()
    assert isinstance(buttons, Gtk.Box)
    assert [b.get_label() for b in buttons.get_children() if isinstance(b, Gtk.Button)] == [
        "Cancel", "Close workspace"
    ]
    keys("-k", "Return")
    assert shell.prompt is None and len(native()) == 2
    sway.command("floating enable")
    keys(
        "-M", "logo", "-M", "shift", "-k", "q", "-m", "shift", "-m", "logo", "-s", "250",
        "-k", "Tab", "-k", "Return",
    )
    pump(lambda: other not in shell.catalogue.tasks, "Native workspace stayed open")
    assert not native() and not sway.subtree(other)
    pump(lambda: shell.catalogue.history, "Controller exit hook not saved")
    assert shell.catalogue.history[0].title == "Resume test"
    assert shell.catalogue.history[0].cwd == str(project / "sub")
    keys("-M", "logo", "-k", "r", "-m", "logo", "-s", "250", "resume test")
    pump(lambda: isinstance(shell.prompt, History), "Workspace history did not open")
    history = shell.prompt
    assert isinstance(history, History)
    assert len(history.matches) == 1
    check_heading(history.heading)
    keys("-k", "Return")
    pump(lambda: shell.current and shell.current.title == "Resume test", "History did not resume")
    resumed = shell.current
    assert resumed and resumed.id != other.id
    assert resumed.command == ["kitty", "bash", "--norc", "-c", "pwd > resume-cwd; exec bash --norc"]
    pump(lambda: len(sway.windows(sway.subtree(resumed))) == 1, "Resumed terminal missing")
    assert resumed.id not in shell.control.owners
    proof = project / "sub" / "resume-cwd"
    pump(lambda: written(proof), "Resumed shell did not start")
    assert proof.read_text().strip() == str(project / "sub")
    print("Workspace close, terminal history and fresh terminal launch passed")


def check_error(dialog: Overlay, title: str) -> None:
    stack = shell.notifications.previews
    pump(
        lambda: (
            stack.window.get_mapped()
            and dialog.error_id in stack.cards
            and stack.cards[dialog.error_id].item.title == title
        ),
        f"Missing notification for {title}",
    )
    item = shell.notifications.feed.history[dialog.error_id]
    assert item.urgent and item.body and not shell.notifications.withdraw(item.id)


def check_centered(dialog: Overlay) -> None:
    rect = dialog.body.get_allocation()
    height = dialog.window.get_allocated_height()
    assert rect.height > 1 and abs(2 * rect.y + rect.height - height) <= 1, (rect.y, rect.height, height)


def background(widget: Gtk.Widget, *, hover: bool = False) -> Gdk.RGBA:
    state = widget.get_state_flags()
    if hover:
        state |= Gtk.StateFlags.PRELIGHT
    color = widget.get_style_context().get_property("background-color", state)
    assert isinstance(color, Gdk.RGBA)
    return color


def check_heading(heading: Gtk.Label) -> None:
    bar = heading.get_parent()
    assert bar is not None
    pump(lambda: bar.get_allocated_height() > 1, "Missing title bar")
    ink, _ = heading.get_layout().get_pixel_extents()
    _, y = heading.get_layout_offsets()
    center = y + ink.y + ink.height / 2
    # An odd number of ink pixels on an even-height bar rounds to a half pixel.
    assert abs(center - bar.get_allocation().y - bar.get_allocated_height() / 2) <= 1


def check_leading(first: Gtk.Label, second: Gtk.Label) -> None:
    """Compare rendered baselines, including GTK's centering inside each line."""
    def baseline(line: Gtk.Label) -> float:
        _, y = line.get_layout_offsets()
        # Scrolled text and its headline can live in separate GDK windows.
        origin = line.translate_coordinates(line.get_toplevel(), 0, y - line.get_allocation().y)
        assert origin
        return origin[1] + line.get_layout().get_baseline() / Pango.SCALE

    # Pango centers a 17px font in a 22px wrapped line at a half-pixel offset.
    gap = baseline(second) - baseline(first)
    assert abs(gap - 22) <= 0.5, (first.get_text(), second.get_text(), gap)


def exercise_app_cache() -> None:
    local = shell.local_apps
    index = local.entries(False)
    assert index and local.entries(False) is index
    assert [app.get_id() for _, _, app in local.entries(True)] == ["backend.desktop"]
    local.monitor.emit("changed")
    assert local.entries(False) is not index

    first = Target.parse("ssh://user@lab/one")
    second = Target.parse("ssh://user@lab/two")
    apps = [
        RemoteApp(f"{i}.desktop", f"App {i:03}", "", "", f"{i:032x}") for i in range(icons.BATCH + 2)
    ]
    last = apps[-1].icon
    snapshot = RemoteMenu(apps, "a" * 32)
    with (
        patch.object(Connection, "run"),
        patch("atowm.session.applications.discover", return_value=snapshot) as discover,
        patch("atowm.session.applications.fetch_icons") as fetch,
    ):
        monitor = shell.window.get_display().get_monitor(0)
        assert monitor
        connections = Connections(shell.pool, lambda: None)
        link = connections.sync({monitor: first})[monitor]
        menu = link.apps
        try:
            # A failed batch must not starve later batches. Missing artwork
            # retries even when the remote catalogue itself is unchanged.
            pixels = bytes(range(256)) * (icons.PIXELS // 256)
            decoded = icons.unpack(icons.pack(pixels))
            assert decoded
            fetch.side_effect = [RequestError("Timeout"), {last: decoded}]
            link.update("/test/master")
            pump(lambda: menu.pending is None, "Initial icon batches did not settle")
            assert set(menu.icons) == {last}
            saved = menu.icons[last]
            assert saved.render(32, 1) is saved.thumbnail
            assert saved.render(32, 2).get_width() == 64
            assert saved.render(72, 2).get_pixels() == pixels
            assert saved.thumbnail.get_width() == 64 and saved.source is decoded.compressed
            assert connections.sync({monitor: second})[monitor] is link
            assert connections.applications(second) is menu and menu.current == Ready(apps)
            connections.sync({})
            assert connections.sync({monitor: first})[monitor] is link
            discover.assert_called_once_with(first.endpoint, "/test/master", None, scan=ANY)

            def images(
                _: Target, batch: tuple[RemoteApp, ...], control: str, *, scan: Scan
            ) -> dict[str, icons.Decoded]:
                assert decoded
                return {app.icon: decoded for app in batch}

            fetch.side_effect = images
            link.update()
            assert isinstance(menu.current, Failed)
            try:
                menu.refresh()
            except ValueError as error:
                assert str(error) == "SSH is not connected"
            else:
                raise AssertionError("Accepted a refresh without SSH")
            link.update("/test/another")
            assert isinstance(menu.current, Checking)
            pump(lambda: menu.pending is None, "Reconnected menu did not settle")
            discover.assert_called_with(first.endpoint, "/test/another", snapshot, scan=ANY)
            assert menu.current == Ready(apps) and menu.icons[last] is saved
            assert [app for call in fetch.call_args_list[2:] for app in call.args[1]] == apps[:-1]
            fetch.reset_mock()
            link.update()
            link.update("/test/third")
            pump(lambda: menu.pending is None, "Warm reconnect did not settle")
            assert menu.current == Ready(apps) and menu.icons[last] is saved
            fetch.assert_not_called()
            assert discover.call_count == 3

            # Repeated commands during one scan schedule one follow-up, with
            # no redundant rows, notifications or unmodified icon transfers.
            readings = []
            detach = menu.subscribe(readings.append)
            report = Mock()
            changed = RemoteApp(apps[0].desktop, "Changed", "", "", "f" * 32)
            discover.side_effect = [snapshot, RemoteMenu([changed, apps[-1]], "b" * 32)]
            for _ in range(10):
                menu.refresh(report)
            pump(lambda: menu.pending is None, "Manual refresh did not settle")
            assert discover.call_count == 5 and readings == [Ready(apps), Ready([changed, apps[-1]])]
            fetch.assert_called_once_with(first.endpoint, (changed,), "/test/third", scan=ANY)
            assert set(menu.icons) == {changed.icon, last} and menu.icons[last] is saved
            report.assert_not_called()
            discover.side_effect = RequestError("Remote command failed", "Missing helper")
            menu.refresh(report)
            pump(lambda: menu.pending is None, "Failed refresh did not settle")
            report.assert_called_once_with("Could not refresh apps on user@lab", "Missing helper")
            detach()
        finally:
            connections.stop()


def exercise_remote() -> None:
    alias = Target.parse("ssh://lab:2222")
    config = subprocess.CompletedProcess([], 0, b"host lab\nuser sam\n")
    with patch("subprocess.run", return_value=config):
        assert login(alias) == "sam@lab"
    with patch("atowm.session.ssh.login", return_value="sam@lab") as resolve:
        first = Device(alias, shell.ssh)
        other = Device(Target.parse("ssh://lab:2222/other"), shell.ssh)
        guide = Device(alias, shell.ssh, live=False)
        assert len(shell.ssh.resolve(alias).listeners) == 2
        pump(lambda: first.name.get_text() == "ssh -p 2222 sam@lab", "SSH alias did not resolve")
        assert other.name.get_text() == first.name.get_text()
        resolve.assert_called_once_with(alias)
        assert guide.name.get_text() == "ssh -p 2222 lab"
        first.destroy()
        other.destroy()
        guide.destroy()
        assert not shell.ssh.resolve(alias).listeners
    previous = shell.current
    assert "backend.desktop" not in {a["desktop"] for a in remote_catalogue()}
    uri = "ssh://user@lab:2222/remote%20only"
    row = RemoteApp("editor.desktop", "A remote editor", "Remote", "editor", "1" * 32)
    target = Target.parse(uri)
    resume = RemoteSession(row.desktop, row.name, "a" * 32, target)
    visible = RemoteSession(row.desktop, row.name, "b" * 32, target)
    ready = Event()
    artwork = Event()

    def fetch(
        _: Target, apps: tuple[RemoteApp, ...], control: str, *, scan: Scan
    ) -> dict[str, icons.Decoded]:
        assert apps == (row,) and control == "/test/master"
        assert artwork.wait(5)
        decoded = icons.unpack(icons.pack(b"\xff" * icons.PIXELS))
        assert decoded
        return {row.icon: decoded}

    def discover(_: object, control: str, previous: RemoteMenu | None, *, scan: Scan) -> RemoteMenu:
        assert control == "/test/master"
        assert ready.wait(5)
        return RemoteMenu([row])

    with (
        patch("atowm.session.applications.discover", side_effect=discover) as lookup,
        patch("atowm.session.applications.fetch_icons", side_effect=fetch) as download,
        patch("atowm.session.ssh.Connection.run"),
        patch("atowm.workspaces.create.check_project") as check,
    ):
        form = Create(shell)
        with patch.object(shell.ssh, "resolve") as resolve_name:
            form.selector.entry.set_text("ssh://example")
            preview = form.selector.rows.entries[0][1].get_child()
            assert isinstance(preview, RemoteLocation)
            path, device = preview.get_children()
            assert isinstance(path, Gtk.Label) and path.get_text() == "~"
            assert isinstance(device, Device) and device.name.get_text() == "ssh example"
            resolve_name.assert_not_called()
        missing = "ssh://user@lab:2222/missing"
        form.selector.entry.set_text(missing)
        check.side_effect = DirectoryError(DirectoryIssue.MISSING, "user@lab · /missing")
        form.selector.accept()
        check_error(form, "Cannot open project")
        notice = shell.notifications.feed.history[form.error_id]
        assert "Directory not found" in notice.body and "/missing" in notice.body
        assert form.picking and form.window.get_focus() is form.selector.entry
        assert form.selector.entry.get_text() == missing
        assert shell.current is previous and missing not in shell.catalogue.projects
        check.side_effect = None
        form.selector.entry.set_text(uri)
        preview = form.selector.rows.entries[0][1].get_child()
        assert isinstance(preview, RemoteLocation)
        path, device = preview.get_children()
        assert isinstance(path, Gtk.Label) and path.get_text() == "/remote only"
        assert isinstance(device, Device) and device.name.get_text() == "ssh -p 2222 user@lab"
        pump(lambda: device.get_allocated_height() > 1, "SSH project preview did not lay out")
        check_leading(path, device.name)
        form.selector.accept()
        pump(lambda: shell.current.id == form.task_id, "Remote workspace did not open")
        assert shell.prompt is None and not shell.launching(shell.current)
        keys("-M", "logo", "-k", "d", "-m", "logo")
        pump(lambda: isinstance(shell.prompt, Launcher), "Remote launcher did not open")
        picker = shell.prompt
        assert isinstance(picker, Launcher)
        task = shell.current
        assert task.project == uri and task.cwd == str(Path.home())
        assert task.title == "remote only"
        content = shell.sections[task.section].members[sway.workspace(task)].open_button.get_child()
        assert isinstance(content, WorkspaceRow) and content.project.get_text() == "/remote only"
        device = content.get_children()[2]
        assert isinstance(device, Device) and device.name.get_text() == "ssh -p 2222 user@lab"
        server = next(bar.server for bar in shell.bars.views.values() if bar.server.get_visible())
        assert server.name.get_text() == "user@lab"
        connection = next(iter(shell.ssh.links.values()))
        assert connection.target.port == 2222 and isinstance(connection.current, Checking)
        connection.update("/test/master")
        assert server.icon.get_style_context().has_class("ssh-connected")
        assert shell.ssh.control_path(Target.parse("ssh://user@lab:2222/elsewhere")) == "/test/master"
        assert shell.ssh.control_path(Target.parse("ssh://user@lab:2223")) == "none"
        with patch("atowm.session.ssh.UNREACHABLE_MS", 20):
            connection.update(detail="No route to host")
        assert not picker.details.get_children() and not picker.error_id
        assert server.icon.get_style_context().has_class("ssh-retrying")
        timer = connection.timer
        connection.update(detail="No route to host")
        assert timer and connection.timer == timer
        pump(lambda: not connection.timer, "SSH outage did not turn the indicator red")
        connection.update(detail="Still offline")
        assert server.icon.get_style_context().has_class("ssh-unreachable")
        assert [app.get_id() for app in picker.matches] == ["backend.desktop"]
        ready.set()
        connection.update("/test/master")
        pump(lambda: row in picker.matches, "Remote discovery did not finish")
        assert picker.matches[picker.index].get_id() == "backend.desktop"
        menu = connection.apps
        (image,) = menu.images
        assert image.get_storage_type() == Gtk.ImageType.ICON_NAME
        picker.entry.set_text("editor")
        assert picker.matches == [row]
        artwork.set()
        pump(lambda: menu.pending is None, "Remote artwork did not finish")
        assert image.get_storage_type() == Gtk.ImageType.SURFACE and image in menu.images
        assert picker.matches == [row] and picker.entry.get_text() == "editor"
        assert not picker.details.get_children() and not picker.error_id
        connection.update(detail="No route to host")
        assert picker.matches == [row] and not picker.error_id
        with patch.object(shell, "spawn") as spawn:
            picker.accept()
            check_error(picker, "Could not open A remote editor on user@lab")
            assert shell.notifications.feed.history[picker.error_id].body == "No route to host"
            assert picker.entry.get_text() == "editor" and not picker.closing
            spawn.assert_not_called()
        connection.update("/test/master")
        pump(lambda: menu.pending is None, "Remote menu did not recover")
        assert picker.matches == [row] and picker.matches[picker.index] == row
        picker.entry.set_text("")
        with patch.object(shell, "spawn") as spawn:
            picker.launch(row)
            args = spawn.call_args.args[1]
            assert args[:3] == ["atowm-viewer", "--", uri]
            assert len(args[3]) == 32 and args[4:] == [row.name, row.desktop]
            picker.launch(row)
            again = spawn.call_args.args[1]
            assert again[3] != args[3] and again[4:] == [row.name, row.desktop]
        assert task.remote
        existing = subprocess.Popen(["sleep", "30"])
        key = visible.session
        shell.viewers[key] = (visible, existing)
        assert [app.get_id() for _, _, app in picker.entries([])] == ["backend.desktop"]
        assert len(picker.entries([row])) == 2
        picker.select(next(i for i, app in enumerate(picker.matches) if app.get_id() == "backend.desktop"))
        for error in (
            Rejected("atowm-remote unavailable", "Command not found"),
            RequestError("SSH connection failed", "No route"),
        ):
            lookup.side_effect = error
            menu.refresh()
            pump(lambda: menu.pending is None, "Remote menu check did not finish")
            assert picker.matches[picker.index].get_id() == "backend.desktop"
            assert not picker.details.get_children()
        # Reopening during an outage offers local wrappers only.
        picker.dismiss()
        pump(lambda: shell.prompt is None, "Launcher did not close")
        shell.action("apps")
        offline = shell.prompt
        assert isinstance(offline, Launcher) and not offline.details.get_children()
        assert [app.get_id() for app in offline.matches] == ["backend.desktop"]
        offline.accept()
        proof = Path.home() / "backend-env"
        pump(
            lambda: proof.exists() and "ATOWM_SSH_PORT=2222" in proof.read_text(),
            "Missing backend environment",
        )
        env = proof.read_text().splitlines()
        assert not menu.listeners and not menu.images
        # Preload with no launcher. Reopening must not issue another request.
        lookup.side_effect = discover
        menu.refresh()
        pump(lambda: menu.pending is None, "Background menu check did not finish")
        count = lookup.call_count
        shell.action("apps")
        warm = shell.prompt
        assert isinstance(warm, Launcher) and row in warm.matches and lookup.call_count == count
        assert next(iter(menu.images)).get_storage_type() == Gtk.ImageType.SURFACE
        assert download.call_count == 1
        # A new desktop entry can share artwork. Search and keyboard navigation
        # must reach every item before the remaining rows have even been built.
        many = [RemoteApp(f"{i}.desktop", f"Item {i:03}", "", "", row.icon) for i in range(80)]
        lookup.side_effect = None
        lookup.return_value = RemoteMenu(many)
        menu.refresh()
        pump(lambda: menu.pending is None, "Menu update did not finish")
        assert row not in warm.matches and download.call_count == 1
        warm.entry.set_text("item")
        assert warm.matches == many and len(warm.rows.entries) < len(many)
        # Offscreen batches and delayed icons allocate the list again. A manual
        # scroll should survive that layout pass even with row zero selected.
        pump(lambda: not warm.filling and warm.scroll.resize_motion.tick is None, "Rows did not settle")
        scroll = warm.scroll.get_vadjustment()
        scroll.set_value(600)
        allocated = Event()
        handler = warm.rows.connect("size-allocate", lambda *_: allocated.set())
        warm.rows.queue_resize()
        pump(allocated.is_set, "Rows did not resize")
        warm.rows.disconnect(handler)
        assert scroll.get_value() == 600
        warm.entry.set_text("item 0")
        assert len(warm.rows.entries) == len(many) and not warm.filling
        warm.entry.set_text("item 079")
        assert warm.matches == [many[-1]]
        warm.entry.set_text("item")
        warm.select(-1)
        assert warm.matches[warm.index] == many[-1]
        lookup.return_value = RemoteMenu([])
        menu.refresh()
        pump(lambda: menu.pending is None, "Menu removal did not finish")
        assert not warm.matches and not menu.icons and not menu.images
        warm.dismiss()
        pump(lambda: shell.prompt is None, "Cached launcher did not close")
        assert "ATOWM_SSH_DESTINATION=user@lab" in env and "ATOWM_REMOTE_PATH=/remote only" in env
        try:
            other = RemoteSession(
                "notes", "Notes", "c" * 32, Target.parse("ssh://user@lab:2222/elsewhere")
            )
            with patch(
                "atowm.workspaces.recovery.sessions", return_value=[other, visible, resume]
            ) as scan:
                actions = shell.sections[task.section].members[sway.workspace(task)].actions
                recover = actions.menu.get_children()[2]
                assert recover.get_accessible().get_name() == "Recover remote windows…"
                recover.activate()
                recovery = shell.prompt
                assert isinstance(recovery, Recovery)
                assert not recovery.more.get_visible() and not recovery.notice.get_visible()
                assert recovery.details.get_visible() and "Checking" in recovery.empty.get_text()
                pump(lambda: recovery.matches == [resume], "Recovery should omit open viewers")
                assert recovery.more.get_visible()
                keys("-M", "alt", "-k", "2", "-m", "alt")
                assert recovery.matches == [resume, other]
                keys("-k", "Down")
                assert recovery.matches[recovery.index] == other
                keys("-M", "alt", "-k", "1", "-m", "alt")
                assert recovery.matches == [resume]
                recovery.entry.set_text("notes")
                assert not recovery.matches and recovery.more.get_visible()
                keys("-k", "Return")
                assert recovery.matches == [other]
                recovery.entry.set_text("no match")
                recovery.entry.set_text("")
                assert recovery.matches == [resume, other]
                keys("-k", "Tab", "-k", "Return")
                assert recovery.matches == [resume] and recovery.window.get_focus() == recovery.entry
                scan.assert_called_once_with(target.endpoint, "/test/master", scan=ANY)
                with patch.object(shell, "spawn") as spawn:
                    recovery.accept()
                    pump(lambda: spawn.called, "Recovery did not attach")
                    assert spawn.call_args.args[1] == ["atowm-viewer", "--", uri, resume.session, row.name]
                    assert spawn.call_args.kwargs["viewer"] == resume
        finally:
            del shell.viewers[key]
            existing.terminate()
            existing.wait()
        terminal = ["kitty", "-o", "close_on_child_death=yes", "atowm-ssh", uri]
        assert task.command == terminal
        for action in ("terminal", "tab", "horizontal", "vertical"):
            with (
                patch.object(shell, "spawn") as spawn,
                patch.object(sway, "prepare_tab", return_value=42) as prepare,
            ):
                shell.action(action)
                assert spawn.call_args.args == (task, terminal)
                assert prepare.call_count == (action == "tab")
                assert spawn.call_args.kwargs["anchor"] == (42 if action == "tab" else None)
        shell.open(previous)
        endpoint = connection.target
        assert not server.get_visible() and endpoint in shell.ssh.idle
        assert not connection.listeners
        assert menu.pending is None
        # The terminal binding arrives after native focus changed but before
        # the shell knows which SSH project now owns the keyboard.
        delayed = delay_refresh()
        sway.switch(task)
        focused = next(w["id"] for w in sway.query("get_workspaces") if w["focused"])
        pump(lambda: shell.desktops.focus == focused, "Remote focus event was lost")
        with patch.object(shell, "spawn") as spawn:
            keys("-M", "logo", "-k", "Return", "-m", "logo")
            pump(lambda: shell.desktops.has_waiting_actions, "Terminal did not wait for focus")
            spawn.assert_not_called()
            delayed.set_result([])
            pump(lambda: spawn.called, "Remote terminal shortcut was lost")
            spawn.assert_called_once()
            assert spawn.call_args.args == (task, terminal)
        assert shell.ssh.links[endpoint] is connection and not shell.ssh.idle
        shell.open(previous)
        GLib.source_remove(shell.ssh.idle[endpoint])
        shell.ssh.expire(endpoint)
        assert connection.stopped.is_set()
        assert not menu.listeners and not menu.icons and menu.pending is None
        connection.update("/test/master")
        assert not server.get_visible() and not shell.ssh.links

        argv = ["remote-only", "--resume", "two words"]
        directory = "/remote only/sub"
        shell.control.remember(
            task, dict(op="remember", remote=True, cwd=directory, command=argv, title="Saved SSH session")
        )
        saved = shell.catalogue.history[0]
        shell.action("history")
        history = shell.prompt
        assert isinstance(history, History)
        history.entry.set_text(saved.title)
        command = ["on-remote", "--cwd", directory, "--", *argv]
        assert history.matches == [saved] and history.command.get_text() == shlex.join(command)
        with patch.object(shell, "spawn") as spawn:
            history.accept()
            pump(lambda: spawn.called, "History did not start the SSH terminal")
            resumed = shell.current
            assert resumed.remote == task.remote and resumed.cwd == str(Path.home())
            assert resumed.id != task.id and resumed.title == saved.title
            spawn.assert_called_once()
            assert spawn.call_args.args == (resumed, command)

        # A desktop controller can resume locally even when the project is offline.
        proof.unlink()
        local = ["sh", "-c", 'env > "$HOME/backend-env"']
        shell.control.remember(task, dict(op="remember", command=local, title="Local SSH client"))
        shell.action("history")
        history = shell.prompt
        assert isinstance(history, History)
        history.entry.set_text("Local SSH client")
        history.accept()
        pump(
            lambda: proof.exists() and "ATOWM_SSH_PORT=2222" in proof.read_text(),
            "History did not launch the local SSH client",
        )
        assert shell.current.command == local and shell.current.remote == target
        for key, value in target.environment().items():
            assert f"{key}={value}" in proof.read_text().splitlines()
    print("Remote workspace, SSH status, discovery, viewer and history routing passed")


def exercise_recovery() -> None:
    recent = shell.current
    target = recent.remote
    assert target
    local = next(t for t in shell.catalogue.tasks if not t.remote)
    shell.open(local)
    with patch.object(shell.catalogue, "remote_endpoints", return_value=set()):
        shell.action("recover")
        empty = shell.prompt
        assert isinstance(empty, Recovery)
        assert empty.empty.get_text() == "No known SSH devices"
        assert not any(w.get_visible() for w in (empty.more, empty.notice, empty.details))
        shell.action("recover")
        pump(lambda: shell.prompt is None, "Recovery did not toggle closed")

    delayed = Target.parse("ssh://me@alpha:2222/a%20%23folder")
    offline = Target.parse("ssh://me@offline")
    first = RemoteSession("a", "Editor", "d" * 32, target)
    second = RemoteSession("b", "Notes", "e" * 32, delayed)
    third = RemoteSession("c", "Clock", "f" * 32, delayed.endpoint)
    fourth = RemoteSession("d", "Browser", "1" * 32, delayed)
    gate = Event()

    def scan(login: Target, control: str, *, scan: Scan) -> list[RemoteSession]:
        if login == offline:
            raise RequestError("SSH connection failed", "Connection refused")
        if login == delayed.endpoint:
            assert gate.wait(5)
            alias = RemoteSession("a", "Editor", first.session, delayed)
            return [second, third, fourth, alias]
        assert login == target.endpoint
        return [first]

    with (
        patch("atowm.session.ssh.Connection.run"),
        patch.object(
            shell.catalogue,
            "remote_endpoints",
            return_value={target.endpoint, delayed.endpoint, offline},
        ),
        patch("atowm.workspaces.recovery.sessions", side_effect=scan) as query,
    ):
        # Dismiss with a populated list and another request still in flight.
        # Neither GTK's header function nor the SSH callback may retain it.
        shell.action("recover")
        early = shell.prompt
        assert isinstance(early, Recovery)
        pump(lambda picker=early: picker.matches == [first], "Could not check dismissal during recovery")
        pending = early.scan
        early.dismiss()
        pump(lambda: shell.prompt is None, "Recovery did not close during a lookup")
        closed = weakref.ref(early)
        del early
        gc.collect()
        assert closed() is None and pending.cancelled
        query.reset_mock()

        keys("-M", "logo", "-M", "shift", "-k", "r", "-m", "shift", "-m", "logo")
        listing = shell.prompt
        assert isinstance(listing, Recovery)
        pump(lambda: listing.matches == [first], "A slow host blocked recovery")
        gate.set()
        pump(lambda: not listing.pending, "Recovery did not finish")
        assert query.call_count == 3 and listing.matches == [third, fourth, second, first]
        assert listing.index == 3 and not listing.more.get_visible()
        assert listing.notice.get_visible() and "offline" in listing.notice.get_text()
        assert "Connection refused" in (listing.notice.get_tooltip_text() or "")
        # One heading per device. Each window carries its own folder.
        assert [bool(row.get_header()) for _, row in listing.rows.entries] == [True, False, False, True]
        for item, row in listing.rows.entries:
            child = row.get_child()
            assert isinstance(child, Gtk.Box) and isinstance(item, RemoteSession)
            columns, _ = child.get_children()
            assert isinstance(columns, Gtk.Box)
            folder = columns.get_children()[1]
            assert isinstance(folder, Gtk.Label) and folder.get_text() == (item.target.path or "~")
        keys("-k", "Down")
        assert listing.index == 0 and "Create workspace" in listing.title.get_text()
        listing.entry.set_text("lab dddd")
        assert listing.matches == [first] and recent.title in listing.title.get_text()
        with patch.object(shell, "spawn") as spawn:
            listing.accept()
            pump(lambda: spawn.called, "Recovery missed an open workspace")
            assert shell.current is recent and spawn.call_args.kwargs["viewer"] == first
        shell.open(local)
        shell.action("recover")
        picker = shell.prompt
        assert isinstance(picker, Recovery)
        picker.entry.set_text("alpha 2222 folder notes")
        pump(lambda: picker.matches == [second], "Missing cross-device search result")
        with patch.object(shell, "spawn") as spawn:
            picker.accept()
            pump(lambda: spawn.called, "Recovery did not recreate a workspace")
            spawn.assert_called_once_with(
                shell.current,
                ["atowm-viewer", "--", delayed.uri, second.session, second.name],
                viewer=second,
            )
            assert shell.current.remote == delayed and shell.current.title == delayed.folder
            assert shell.current.command == terminal_command(delayed.uri)
    print("Global recovery, partial failure, selection and workspace routing passed")


def exercise_launcher(task: Task) -> None:
    keys("-M", "logo", "-k", "d", "-m", "logo", "-s", "100", "fix")
    picker = shell.prompt
    assert isinstance(picker, Launcher)
    pump(lambda: picker.transition.value == 1, "Launcher did not open")
    assert picker.window.get_focus() is picker.entry and picker.entry.get_text() == "fix"
    keys("-M", "ctrl", "-k", "Tab", "-m", "ctrl")
    assert picker.window.get_focus() is picker.entry
    keys("-k", "Tab")
    assert picker.window.get_focus() is picker.close and "Close" in picker.hints.get_text()
    keys("-M", "shift", "-k", "Tab", "-m", "shift")
    assert picker.window.get_focus() is picker.entry
    keys("-k", "Tab")
    assert picker.window.get_focus() is picker.close
    keys("ture")
    assert picker.window.get_focus() is picker.entry and picker.entry.get_text() == "fixture"
    assert [app.get_id() for app in picker.matches] == ["fixture.desktop"]
    check_heading(picker.heading)
    check_centered(picker)
    row = picker.rows.get_selected_row()
    assert row is not None
    assert picker.scroll.get_allocated_height() == row.get_allocated_height() + 2
    assert background(row, hover=True) == row.get_style_context().lookup_color("glassRaised")[1]
    send_key(picker.window, Gdk.KEY_Home)
    assert picker.entry.get_position() == 0
    send_key(picker.window, Gdk.KEY_End)
    assert picker.entry.get_position() == len("fixture")
    # The same app stays mounted while filtering, including a change of rank.
    picker.entry.set_text("KITTY")
    assert picker.rows.get_row_at_index(1) is row and picker.position.get_text() == "1/2"
    picker.entry.set_text("fixture")
    assert picker.rows.get_selected_row() is row and picker.position.get_text() == "1/1"
    filtered = picker.body.get_allocated_height()
    picker.entry.set_text("")
    pump(
        lambda: (
            picker.scroll.resize_motion.tick is None and picker.body.get_allocated_height() > filtered
        ),
        "Launcher did not restore the list",
    )
    check_centered(picker)
    full = picker.body.get_allocated_height()
    assert "kitty-open.desktop" not in {app.get_id() for app in picker.matches}
    with patch.dict(shell.catalogue.appearance, motion=True):
        picker.entry.set_text("fixture")
        pump(
            lambda: filtered < picker.body.get_allocated_height() < full,
            "Launcher did not shrink gradually",
        )
        check_centered(picker)
        picker.entry.set_text("no matching applications")
        pump(lambda: picker.scroll.resize_motion.tick is None, "Empty launcher did not settle")
        check_centered(picker)
    keys("-k", "Return")
    assert shell.prompt is picker and not picker.matches
    picker.entry.set_text("KITTY")
    assert picker.rows.get_row_at_index(1) is row, "Filtering rebuilt the launcher row"
    assert [app.get_id() for app in picker.matches] == ["kitty.desktop", "fixture.desktop"]
    for index, name in enumerate(["kitty", "application-x-executable"]):
        row = picker.rows.get_row_at_index(index)
        assert row is not None
        content = row.get_child()
        assert isinstance(content, Gtk.Box)
        image = content.get_children()[0]
        assert isinstance(image, Gtk.Image)
        icon, _ = image.get_gicon()
        assert isinstance(icon, Gio.ThemedIcon) and name in icon.get_names()
    keys("-k", "Tab", "-k", "Down")
    assert picker.index == 1 and picker.window.get_focus() is picker.entry
    with patch.object(shell, "spawn") as spawn:
        keys("-k", "Return")
        pump(lambda: shell.prompt is None, "Launcher did not close")
        assert picker.rows.filtered == {}
        entry = Path.home() / ".local/share/applications/fixture.desktop"
        spawn.assert_called_once_with(
            task,
            [
                "kitty",
                "--",
                "echo",
                "two words",
                "Console tools",
                "--icon",
                "missing-test-icon",
                str(entry),
                "%",
            ],
            cwd=str(Path.home() / ".config"),
        )
    shell.action("apps")
    picker = shell.prompt
    assert isinstance(picker, Launcher)
    picker.entry.set_text("fixture")
    with patch("atowm.session.launcher.command", side_effect=ValueError("Missing application command")):
        picker.accept()
        check_error(picker, "Could not launch Console tools")
    assert shell.prompt is None
    keys("-M", "logo", "-k", "d", "-m", "logo", "-s", "250", "kitty", "-k", "Return")


def exercise_help() -> None:
    def headings(widget: Gtk.Widget) -> Iterator[str]:
        if isinstance(widget, Gtk.Label) and widget.get_style_context().has_class("field"):
            assert not widget.get_layout().is_ellipsized(), widget.get_text()
            yield widget.get_text()
        elif isinstance(widget, Gtk.Container):
            for child in widget.get_children():
                yield from headings(child)

    keys("-M", "logo", "-k", "slash", "-m", "logo")
    pump(lambda: shell.help and shell.help.window.get_mapped(), "Help did not open")
    assert shell.help
    check_heading(shell.help.heading)
    titles = set(headings(shell.help.scroll))
    assert {"WORKSPACES", "GUIDE CONTROLS", "LAYOUTS", "SKYDIVE"} <= titles
    wide = shell.help.body.get_allocated_width()
    hold("g")
    assert not shell.help, "Help retained keyboard focus over the guide"

    monitor = shell.window.get_display().get_monitor(0)
    assert monitor
    original = monitor.get_geometry()
    try:
        sway.command("output HEADLESS-1 mode 640x580")
        pump(lambda: monitor.get_geometry().width == 640, "Output did not shrink")
        keys("-M", "logo", "-k", "slash", "-m", "logo")
        pump(lambda: shell.help and shell.help.window.get_mapped(), "Help did not reopen")
        assert shell.help
        assert 1 < shell.help.body.get_allocated_width() < 640 < wide
        scroll = shell.help.scroll
        assert set(headings(scroll)) == titles
        vertical = scroll.get_vadjustment()
        end = vertical.get_upper() - vertical.get_page_size()
        keys("-k", "Page_Down")
        assert 0 < vertical.get_value() < end
        keys("-k", "End")
        assert vertical.get_value() == end
        keys("-k", "Home")
        assert vertical.get_value() == 0
        keys("-M", "logo", "-k", "slash", "-m", "logo")
        pump(lambda: shell.help is None, "Help shortcut did not toggle")
    finally:
        sway.command(f"output HEADLESS-1 mode {original.width}x{original.height}")
        pump(lambda: monitor.get_geometry().width == original.width, "Output did not recover")


def exercise_presets() -> None:
    previous = shell.current
    with patch.object(shell.notifications, "error") as error:
        shell.action("new Missing")
        error.assert_called_once()
        assert shell.form is None and shell.current is previous

    terminal = ["kitty", "bash", "--norc"]
    with patch.dict(shell.default_presets, clear=True), patch.object(shell, "spawn") as spawn:
        shell.action("home")
        assert shell.current.is_home and shell.current is not previous
        project = Create(shell)
        project.choose(str(Path.home() / "keyboard"))
        pump(lambda: project.project is not None, "Project inspection failed")
        assert project.initial_app.get_active_text() == "None"
        assert project.status.get_text() == "Create empty workspace"
        assert project.title.get_placeholder_text() == "Workspace"
        project.create()
        pump(lambda: shell.current.id == project.task_id, "Empty workspace did not open")
        assert shell.current.title == "Workspace" and not sway.windows(sway.subtree(shell.current))
        spawn.assert_not_called()
        shell.open(previous)

    uri = "ssh://user@lab:2222/remote%20folder"
    with patch.dict(
        shell.presets,
        Coding={
            "local": [
                {"localCommand": terminal},
                {"localApp": "kitty.desktop", "rightOf": 1, "size": 40},
                {"localCommand": terminal, "below": 2, "size": 35},
                {"localCommand": terminal, "tabWith": 1},
            ],
            "remote": [
                {"localCommand": terminal},
                {"remoteApp": "editor.desktop", "rightOf": 1},
                {"remoteCommand": ["htop", "--filter", "two words"], "below": 2},
            ],
        },
    ):
        shell.action("new")
        assert shell.form and shell.form.initial_app.get_active_id() == "Terminal"
        shell.form.dismiss()
        pump(lambda: shell.form is None, "Default preset form did not close")
        sway.command("bindsym --no-repeat Mod4+Shift+y nop atowm-new Coding")
        keys("-M", "logo", "-M", "shift", "-k", "y", "-m", "shift", "-m", "logo")
        form = shell.form
        assert form and form.picking and "Coding" in form.heading.get_text()
        assert shell.current is previous and form.initial_app.get_active_id() == "Coding"
        form.choose(str(Path.home() / "keyboard"))
        pump(lambda: form.project, "Project inspection failed")
        assert not form.heading.get_layout().is_ellipsized()
        assert form.initial_app.get_accessible().get_name() == "Preset"
        form.initial_app.set_active_id("")
        assert form.status.get_text() == "Create empty workspace"
        form.initial_app.set_active_id("Terminal")
        assert form.status.get_text() == "Open Terminal"
        form.initial_app.set_active_id("Coding")
        assert form.status.get_text() == "Open Coding"
        form.mode.set_active_id("existing")
        form.choice.set_active_id(str(Path.home() / "review"))
        form.create()
        pump(lambda: shell.current.id == form.task_id, "Preset did not open the selected checkout")
        task = shell.current
        assert task.cwd == str(Path.home() / "review") and task.command == terminal
        assert task.id not in shell.control.owners
        pump(lambda: len(sway.windows(sway.subtree(task))) == 4, "Preset did not place four windows")
        root = sway.subtree(task)
        assert any(n["layout"] == "tabbed" and len(n["nodes"]) == 2 for n in sway.nodes(root))
        right = sorted(sway.windows(root), key=lambda n: n["rect"]["x"])[-2:]
        top, bottom = sorted((w["rect"] for w in right), key=lambda rect: rect["y"])
        assert top["x"] == bottom["x"] and top["y"] < bottom["y"]
        assert abs(top["width"] / root["rect"]["width"] - 0.4) < 0.03
        assert abs(bottom["height"] / (top["height"] + bottom["height"]) - 0.35) < 0.03
        shell.open(previous)
        shell.open(task)
        pump(lambda: not shell.launching(task), "Preset still launching")
        assert len(sway.windows(sway.subtree(task))) == 4
        shell.open(previous)
        shell.close_workspace(task)
        pump(lambda: task not in shell.catalogue.tasks, "Preset failed to close")

        spawn = shell.spawn

        # Keep native placement and grants. Substitute a local terminal for the
        # two transport processes so the test needs no live SSH host.
        with (
            patch("atowm.session.ssh.Connection.run"),
            patch("atowm.workspaces.create.check_project"),
            patch.object(
                shell, "spawn", side_effect=lambda task, _, **options: spawn(task, terminal, **options)
            ) as launches,
        ):
            empty = Create(shell, "Coding")
            empty.selector.entry.set_text(uri)
            keys("-M", "shift", "-k", "Return", "-m", "shift")
            pump(lambda: shell.current.id == empty.task_id, "Shift+Enter did not open SSH")
            assert shell.current.project == uri and shell.prompt is None
            launches.assert_not_called()
            with patch.dict(shell.default_presets, remote="Coding"):
                remote = Create(shell)
            assert "Terminal" in remote.heading.get_text()
            remote.selector.entry.set_text(uri)
            assert "Coding" in remote.heading.get_text()
            remote.selector.accept()
            pump(lambda: shell.current.id == remote.task_id, "SSH preset did not open")
            task = shell.current
            pump(lambda: len(sway.windows(sway.subtree(task))) == 3, "SSH layout did not finish")
            assert shell.prompt is None
            first, viewer, command = launches.call_args_list
            assert first.args[1] == terminal and task.id not in shell.control.owners
            session = viewer.kwargs["viewer"]
            assert session.target == Target.parse(uri) and session.session in shell.viewers
            assert viewer.args[1] == [
                "atowm-viewer",
                "--",
                uri,
                session.session,
                "editor",
                "editor.desktop",
            ]
            assert command.args[1] == [*terminal_command(uri), "--", "htop", "--filter", "two words"]
            for node in sway.windows(sway.subtree(task)):
                env = Path(f"/proc/{node['pid']}/environ").read_bytes().split(b"\0")
                assert b"ATOWM_REMOTE_PATH=/remote folder" in env
                assert b"ATOWM_SSH_DESTINATION=user@lab" in env and b"ATOWM_SSH_PORT=2222" in env
            shell.open(previous)
            shell.close_workspace(task)
            pump(lambda: task not in shell.catalogue.tasks, "SSH layout failed to close")
    # A missing app only blocks its dependents. An independent tab can still open.
    with (
        patch.dict(
            shell.presets,
            Partial={
                "local": [
                    {"localCommand": terminal},
                    {"localApp": "missing-app.desktop", "rightOf": 1},
                    {"localCommand": terminal, "below": 2},
                    {"localCommand": terminal, "tabWith": 1},
                ]
            },
        ),
        patch.object(shell.notifications, "error") as error,
    ):
        home = Create(shell, "Partial")
        home.choose(None)
        pump(lambda: shell.current is not previous, "Home preset did not open")
        task = shell.current
        pump(lambda: len(sway.windows(sway.subtree(task))) == 2, "Independent tab did not open")
        assert (
            task.is_home and error.call_count == 1 and "missing-app.desktop" in error.call_args.args[1]
        )
        assert any(n["layout"] == "tabbed" for n in sway.nodes(sway.subtree(task)))
        shell.open(previous)
        shell.close_workspace(task)
        pump(lambda: task not in shell.catalogue.tasks, "Home preset failed to close")
    print("Workspace preset binding, checkout, splits, tabs and SSH launch routing passed")


def exercise_keyboard() -> None:
    repo = Path.home() / "keyboard"
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.org",
            "commit",
            "-qm",
            "first",
            "--allow-empty",
        ],
        check=True,
    )
    linked = Path.home() / "review"
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "-qb", "review", str(linked)], check=True)
    shell.catalogue.projects.append(str(repo))

    # With both checkout and application pickers, the full form must still
    # leave a margin above and below the frame on a small display.
    monitor = shell.window.get_display().get_monitor(0)
    assert monitor
    original = monitor.get_geometry()
    try:
        sway.command("output HEADLESS-1 mode 640x480")
        pump(lambda: monitor.get_geometry().height == 480, "Output did not shrink")
        long_name = "Editor with a long name " * 8
        editor = {"local": [{"localCommand": ["kitty"]}]}
        with patch.dict(shell.presets, {"Editor": editor, long_name: editor}):
            small = Create(shell, long_name)
            pump(small.heading.get_mapped, "Preset picker did not open")
            assert small.body.get_allocated_width() == 588
            small.choose(str(repo))
            pump(small.reveal.get_child_revealed, "Small workspace form did not open")
            assert small.initial_app.get_mapped() and small.body.get_allocated_width() == 588
            assert small.window.get_allocated_height() == 480
            assert small.body.get_allocated_height() <= 460
            check_centered(small)
            # A 720p output at 1.75× has only 411 logical pixels. The app
            # moves beside the title without losing focus or changing its value.
            small.initial_app.set_active_id("Editor")
            small.initial_app.grab_focus()
            focus = small.window.get_focus()
            assert focus and focus.is_ancestor(small.initial_app)
            sway.command("output HEADLESS-1 mode 1280x720 scale 1.75")
            pump(
                lambda: small.window.get_allocated_height() == 411
                and small.body.get_allocated_height() <= 391,
                "Workspace actions clipped at 1.75×",
            )
            check_centered(small)
            assert small.initial_app.get_active_id() == "Editor" and small.window.get_focus() == focus
            keys("-M", "shift", "-k", "Tab", "-m", "shift")
            assert small.window.get_focus() == small.title
            keys("-k", "Tab")
            assert small.window.get_focus() == focus
            sway.command("output HEADLESS-1 mode 640x480 scale 1")
            pump(lambda: small.body.get_allocated_height() > 391, "Workspace fields stayed compact")
            assert small.window.get_focus() == focus
            keys("-k", "Tab")
            assert small.window.get_focus() == small.submit
            small.dismiss()
            pump(lambda: shell.form is None, "Small workspace form did not close")
    finally:
        sway.command(f"output HEADLESS-1 mode {original.width}x{original.height} scale 1")
        pump(lambda: monitor.get_geometry().height == original.height, "Output did not recover")

    keys("-M", "logo", "-k", "n", "-m", "logo")
    pump(lambda: shell.form is not None, "Super+N did not open Workspace")
    form = shell.form
    assert form is not None
    pump(form.window.get_mapped, "Form did not map")
    pump(lambda: form.transition.value == 1, "Workspace did not finish opening")
    check_heading(form.heading)
    check_centered(form)
    assert form.window.get_focus() is form.selector.entry
    assert form.selector.options[0] is None
    go = form.selector.go
    assert go.get_label() == "Continue" and form.submit.get_label() == "Create"
    assert background(go) == go.get_style_context().lookup_color("glassLight")[1]
    # An exact match jumps ahead of another retained row, including when
    # the exact match itself was selected before filtering.
    selector = form.selector
    selector.projects.extend(("/projects/beta-app", "/projects/app"))
    selector.filter()
    selector.rows.select(len(selector.options) - 1)
    selector.entry.set_text("app")
    assert selector.rows.get_selected_row() is selector.rows.get_row_at_index(0)
    assert selector.index == 0 and selector.selected_path() == "/projects/app"
    assert go.get_label() == "Continue"
    del selector.projects[-2:]
    selector.entry.set_text("")
    form.selector.projects.extend(f"/project/{n}" for n in range(20))
    form.selector.filter()
    keys("-k", "Page_Down")
    assert selector.index == selector.page_size and form.window.get_focus() == selector.entry
    assert selector.scroll.get_vadjustment().get_value() > 0
    keys("ky", "-k", "Tab", "bd")
    assert selector.entry.get_text() == "kybd" and form.window.get_focus() == selector.entry
    keys("-M", "shift", "-k", "Tab", "-m", "shift")
    assert form.window.get_focus() == form.close
    keys("-k", "Tab")
    assert form.window.get_focus() == selector.entry and not selector.entry.get_selection_bounds()
    pump(lambda: selector.scroll.resize_motion.tick is None, "Filtered projects did not settle")
    assert selector.index == 0 and selector.scroll.get_vadjustment().get_value() == 0
    check_centered(form)
    # Browse in the same overlay without opening another tiled window.
    selector.browse_button.clicked()
    browser = form.browser
    assert browser is not None
    pump(lambda: browser.get_mapped() and not form.pages.get_transition_running(), "Browser did not open")
    check_centered(form)
    assert form.body.get_allocated_width() == 720
    assert browser.select.get_mapped()
    send_key(form.window, Gdk.KEY_Escape, presses=2)
    assert form.window.get_focus() is selector.entry and selector.entry.get_text() == "kybd"
    selector.browse_button.clicked()
    assert browser.chooser.select_filename(str(repo))
    pump(lambda: browser.chooser.get_filename() == str(repo), "Folder was not selected")
    browser.select.clicked()
    pump(lambda: form.project and form.project.path == repo, "Browse lost the project path")
    form.show_picker()
    assert selector.entry.get_text() == "kybd"
    keys("-k", "Return")
    pump(lambda: form.project and form.project.path == repo, "Project keys failed")
    pump(form.folder.get_child_revealed, "Project path did not appear in the title bar")
    assert form.path_label.get_text() == "~/keyboard"
    check_heading(form.heading)
    check_centered(form)
    # Tracked words with spaces must reserve the same line as "CHECKOUT".
    pump(form.reveal.get_child_revealed, "Checkout controls did not appear")
    for control in (form.title, form.mode, form.choice):
        (caption,) = control.list_mnemonic_labels()
        assert isinstance(caption, Gtk.Label) and not caption.get_layout().is_ellipsized()
        assert caption.get_allocated_height() == 18
        offset = control.translate_coordinates(caption, 0, 0)
        assert offset and offset[1] - caption.get_allocated_height() == 8
    check_leading(form.status, form.detail)
    form.back.clicked()
    assert form.picking and not form.back.get_sensitive()
    assert form.selector.entry.get_text() == "kybd" and form.selector.options[0] == str(repo)
    # Holding the key opens the options without accepting them too.
    send_key(form.window, Gdk.KEY_Return, presses=2)
    pump(lambda: not form.picking and form.project, "Project selection was lost on back")
    assert not form.busy and not form.closing
    assert form.title.get_style_context().has_class("current-field")
    assert "↑↓" not in form.hint.get_text()
    keys("-k", "Tab", "-k", "KP_Down")
    assert "↑↓" in form.hint.get_text()
    pump(lambda: form.detail.get_text() == str(linked), "Linked worktree was not previewed")
    keys("-k", "Down")
    pump(lambda: form.mode.get_active_id() == "new", "Arrow selection failed")
    assert f"atowm/{form.task_id}" in form.status.get_text()
    assert form.title.get_placeholder_text() == "Terminal"
    target = Path(form.detail.get_text())
    assert target == Path.home() / ".atowm" / "worktrees" / form.task_id
    assert not target.exists()
    keys("-k", "Tab", "-k", "Tab")
    assert form.initial_app.get_style_context().has_class("current-field")
    keys("-k", "Tab")
    assert form.window.get_focus() is form.submit, form.window.get_focus()
    keys("-M", "shift", "-k", "Tab", "-k", "Tab", "-m", "shift")
    pump(lambda: form.base_button.get_style_context().has_class("current-field"), "Shift+Tab lost focus")
    send_key(form.window, Gdk.KEY_Return, presses=2)
    assert form.editing and form.window.get_focus() is form.editing.entry
    assert form.submit.get_label() == "Create"
    keys("-M", "alt", "-k", "Up", "-m", "alt")
    assert not form.editing and form.window.get_focus() is form.base_button
    keys("-k", "Down")
    assert form.editing and form.editing.index == 1
    keys("-M", "shift", "-k", "Tab", "-m", "shift")
    assert not form.editing and form.mode.get_style_context().has_class("current-field")
    assert form.base == "refs/heads/main"
    form.show_branches()
    with patch.object(form, "launch") as launch:
        form.submit.clicked()
        launch.assert_called_once()
        assert launch.call_args.kwargs["choice"] == "refs/heads/main"
    assert not form.editing and form.window.get_focus() == form.base_button
    plan = form.status.get_text(), form.detail.get_text()
    release = Event()

    def rejected(*_: object) -> None:
        release.wait(5)
        raise ValueError("Git rejected the checkout")

    with patch.object(Project, "create_worktree", side_effect=rejected) as checkout:
        try:
            form.submit.clicked()
            pump(lambda: checkout.called, "Checkout did not start")
            assert form.busy and not any(
                control.is_sensitive() for control in (*form.detail_order, form.back, form.close)
            )
            form.submit.clicked()
            form.back.clicked()
            form.close.clicked()
            keys("-k", "Return", "-M", "ctrl", "-k", "Return", "-m", "ctrl", "-k", "Escape")
            assert form.busy and not form.closing and not form.picking
            assert (form.status.get_text(), form.detail.get_text()) == plan
            checkout.assert_called_once()
        finally:
            release.set()
        check_error(form, "Could not create workspace")
    assert shell.notifications.feed.history[form.error_id].body == "Git rejected the checkout"
    assert shell.form is form and not form.busy and form.submit.is_sensitive()
    assert not target.exists() and not any(t.id == form.task_id for t in shell.catalogue.tasks)
    # A post-checkout hook can report failure after the worktree is registered.
    hook = repo / ".git/hooks/post-checkout"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    try:
        form.create()
        pump(lambda: form.mode.get_active_id() == "existing", "Saved checkout was lost")
        assert form.choice.get_active_id() == str(target)
        assert "Worktree saved" in shell.notifications.feed.history[form.error_id].body
        with patch.object(shell.catalogue, "save", side_effect=OSError("Retry failed")):
            form.create()
            pump(lambda: not form.busy, "Checkout retry did not finish")
        assert "Retry failed" in shell.notifications.feed.history[form.error_id].body
        assert set(Project.inspect(repo).worktrees) == {str(target), str(linked)}
    finally:
        hook.unlink()
    form.dismiss()
    pump(lambda: shell.form is None, "Could not leave the workspace form")

    def new_checkout() -> Create:
        dialog = Create(shell)
        dialog.choose(str(repo))
        pump(lambda: dialog.project is not None, "Could not reopen project")
        dialog.mode.set_active_id("new")
        return dialog

    # A failed catalogue write must leave the real checkout intact and discoverable.
    saving = new_checkout()
    created = Path(saving.detail.get_text())
    with patch.object(shell.catalogue, "save", side_effect=OSError("Disk full")):
        saving.create()
        # Mirror a disconnected output before GTK receives the checkout result.
        saving.window.destroy()
        saving.on_close()
        check_error(saving, "Could not create workspace")
    assert shell.form is None and not any(t.id == saving.task_id for t in shell.catalogue.tasks)
    reason = shell.notifications.feed.history[saving.error_id].body
    assert "Disk full" in reason and "Existing worktree" in reason and saving.task_id in reason
    assert str(created) in Project.inspect(repo).worktrees

    server = Path.home() / "keyboard-server"
    subprocess.run(["git", "clone", "-q", str(repo), str(server)], check=True)
    subprocess.run(
        ["git", "-C", str(server), "update-ref", "--stdin"],
        input="create refs/heads/new/topic HEAD\n"
        + "".join(f"create refs/heads/series/{i:02d} HEAD\n" for i in range(40)),
        text=True,
        check=True,
    )
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", str(server)], check=True)
    remote = new_checkout()
    remote.base_button.grab_focus()
    assert "local main" in remote.status.get_text()
    keys("new/topic")
    picker = remote.editing
    assert picker and remote.window.get_focus() is picker.entry
    assert picker.entry.get_text() == "new/topic"
    assert remote.base_button.get_mapped() and remote.summary.get_mapped()
    assert picker.menu.get_mapped() and remote.initial_app.get_mapped()
    assert not remote.submit.is_sensitive()
    keys("-M", "ctrl", "-k", "Return", "-m", "ctrl")
    assert remote.editing and not remote.busy
    release = Event()
    with patch.object(Project, "list_remote", side_effect=lambda *_: release.wait(5) and []) as read:
        try:
            keys("-k", "F5", "-k", "F5")
            pump(lambda: read.called, "Remote branch lookup did not start")
            assert read.call_count == 1 and picker.position.get_text() == "Refreshing…"
            keys("-k", "Escape")
            assert not picker.request and remote.window.get_focus() is remote.base_button
            assert remote.base == "refs/heads/main"
        finally:
            release.set()
    keys("-k", "Return")
    picker.entry.set_text("new/topic")
    keys("-k", "F5")
    pump(lambda: not picker.request, "Remote branch listing stalled")
    assert remote.submit.is_sensitive() and not remote.error_id and "F5" in remote.hint.get_text()
    picker.entry.set_text("series/")
    assert len(picker.rows.entries) == picker.page_size < len(picker.options)
    keys("-k", "Page_Down")
    assert picker.index == picker.page_size and picker.offset == picker.index
    with input_devices():
        seat = picker.scroll.get_display().get_default_seat()
        pump(lambda: seat.get_pointer(), "No pointer for the branch list")
        scroll_down(picker.scroll)
    assert picker.offset == picker.page_size + 1 and picker.index == picker.page_size
    assert not remote.submit.is_sensitive() and "Select" not in remote.hint.get_text()
    keys("-k", "Return", "-M", "ctrl", "-k", "Return", "-m", "ctrl")
    assert remote.editing and not remote.busy
    picker.adjustment.set_value(picker.index)
    assert remote.submit.is_sensitive()
    selected = picker.options[picker.index]
    subprocess.run(["git", "-C", str(server), "branch", "series/0"], check=True)
    keys("-k", "F5")
    pump(lambda: not picker.request, "Remote branch refresh stalled")
    assert picker.entry.get_text() == "series/" and picker.options[picker.index] == selected
    assert picker.index == picker.page_size + 1
    keys("-k", "Return", "-k", "Return")
    picker.entry.set_text("series/")
    picker.select(picker.options.index(selected))
    subprocess.run(["git", "-C", str(server), "branch", "-D", selected.branch], check=True)
    keys("-k", "F5")
    check_error(remote, "Base branch removed")
    assert remote.base is None and remote.status.get_text() == "Choose a base branch"
    assert picker.entry.get_text() == "series/" and not remote.submit.is_sensitive()
    keys("-k", "Return")
    assert remote.editing and picker.rows.get_selected_row() is None
    keys("-k", "Down")
    assert remote.submit.is_sensitive() and picker.index == picker.offset
    picker.entry.set_text("new/topic")
    keys("-k", "Return")
    assert remote.base_label.get_text() == "origin/new/topic"
    assert "latest origin/new/topic" in remote.status.get_text()
    destination = Path(remote.detail.get_text())
    server.rename(server.with_suffix(".offline"))
    remote.create()
    check_error(remote, "Could not create workspace")
    assert "origin/new/topic" in shell.notifications.feed.history[remote.error_id].body
    assert not destination.exists()
    assert not any(task.id == remote.task_id for task in shell.catalogue.tasks)
    assert shell.form is remote and remote.submit.is_sensitive() and remote.base
    server.with_suffix(".offline").rename(server)
    subprocess.run(["git", "-C", str(server), "branch", "-D", "new/topic"], check=True)
    keys("-M", "ctrl", "-k", "Return", "-m", "ctrl")
    pump(lambda: remote.base is None, "Deleted branch was still eligible for creation")
    assert remote.window.get_focus() is remote.base_button and not remote.editing
    assert "origin/new/topic was removed" in shell.notifications.feed.history[remote.error_id].body
    assert not remote.submit.is_sensitive() and not destination.exists()
    remote.dismiss()
    pump(lambda: shell.form is None, "Could not leave the workspace form")

    subprocess.run(["git", "-C", str(repo), "remote", "add", "mirror", str(server)], check=True)
    form = new_checkout()
    form.base_button.clicked()
    assert form.branches
    assert form.branches.remote.get_active_id() == "origin"
    form.branches.remote.set_active_id("mirror")
    form.branches.entry.set_text("mirror/main")
    keys("-k", "Tab")
    focus = form.window.get_focus()
    assert focus and focus.is_ancestor(form.branches.remote)
    keys("-k", "F5")
    pump(lambda: not form.branches.request, "Listing did not recover after reconnect")
    assert form.window.get_focus() is form.branches.entry
    # The selected remote advances after listing. Ctrl+Enter must use the
    # highlighted remote's new tip, even though the saved base is local.
    subprocess.run(
        ["git", "-C", str(server), "-c", "user.name=Test", "-c", "user.email=test@example.org",
         "commit", "-qm", "advanced", "--allow-empty"],
        check=True,
    )
    target = Path(form.detail.get_text())
    with held_modifier("ctrl", "-k", "Return"):
        pump(lambda: "Create from selection" in form.hint.get_text(), "Missing branch shortcut")
    pump(
        lambda: shell.current and shell.current.id == form.task_id, "Ctrl+Enter did not create workspace"
    )
    assert shell.current and shell.current.cwd == str(target)
    assert subprocess.check_output(["git", "-C", str(target), "rev-parse", "HEAD"]) == (
        subprocess.check_output(["git", "-C", str(server), "rev-parse", "main"])
    )
    assert sum(t.id == form.task_id for t in shell.catalogue.tasks) == 1
    assert shell.current.title == "Terminal" and shell.current.section == "Active"
    assert (
        subprocess.check_output(
            ["git", "-C", str(target), "branch", "--show-current"], text=True
        ).strip()
        == f"atowm/{form.task_id}"
    )
    worktrees = shell.activity.worktrees
    pump(lambda: worktrees.branch(str(target)) == f"atowm/{form.task_id}", "Linked branch missing")
    shell.action("switch")
    switcher = shell.prompt
    assert isinstance(switcher, Switcher)
    switcher.entry.set_text("topic/renamed")
    assert not switcher.matches
    subprocess.run(["git", "-C", str(target), "switch", "-qc", "topic/renamed"], check=True)
    pump(lambda: switcher.matches == [shell.current], "Search missed a branch change without a row")
    assert worktrees.branch(str(target)) == "topic/renamed"
    switcher.dismiss()
    pump(lambda: shell.prompt is None, "Switcher did not close")
    shell.action("workspaces")
    guide = shell.guide
    assert guide
    _, name, folder, project, branch, number = guide.window.heading.get_children()
    assert isinstance(number, Gtk.Label) and number.get_text() == str(guide.index % 9 + 1)
    assert isinstance(name, Gtk.Label) and name.get_text() == "Terminal"
    assert isinstance(folder, Gtk.Image)
    assert isinstance(project, Gtk.Label) and project.get_text() == repo.name
    assert isinstance(branch, Branch) and branch.name.get_text() == "topic/renamed"
    for detail in (folder, project, *branch.get_children()):
        style = detail.get_style_context()
        assert style.get_color(detail.get_state_flags()) == style.lookup_color("steelSecondary")[1]
    guide.close()
    keys("-M", "logo", "-k", "n", "-m", "logo")
    pump(lambda: shell.form is not None, "Workspace did not reopen for quick launch")
    direct = shell.form
    assert direct is not None
    keys("kybd", "-M", "ctrl", "-k", "Return", "-m", "ctrl")
    pump(lambda: shell.current and shell.current.id == direct.task_id, "Default launch failed")
    assert direct.picking, "Quick launch flashed the options form"
    assert shell.current and shell.current.cwd == str(repo)
    assert shell.current.title == "Terminal 2"
    keys("-M", "logo", "-k", "n", "-m", "logo")
    pump(lambda: shell.form is not None, "Workspace did not reopen")
    invalid = shell.form
    assert invalid is not None
    keys(str(repo / "missing"), "-k", "Return")
    check_error(invalid, "Cannot open project")
    assert "Directory not found" in shell.notifications.feed.history[invalid.error_id].body
    first_error = invalid.error_id
    assert invalid.picking and invalid.window.get_focus() is invalid.selector.entry
    assert invalid.selector.entry.get_text() == str(repo / "missing")
    hint = invalid.selector.hint.get_label()
    assert "Ctrl+Enter" not in hint and "Shift+Enter" not in hint
    assert invalid.body.get_allocated_width() == 720
    for modifier, shortcut in (("ctrl", "Ctrl+Enter"), ("shift", "Shift+Enter")):
        with held_modifier(modifier):
            pump(lambda: shortcut in invalid.selector.hint.get_text(), f"Missing {shortcut}")
            assert not invalid.selector.hint.get_layout().is_ellipsized()
        pump(lambda: invalid.selector.hint.get_label() == hint, "Stale modifier hint")
    keys("-M", "ctrl", "-k", "Return", "-m", "ctrl")
    pump(lambda: not invalid.busy, "Quick launch did not finish")
    check_error(invalid, "Cannot open project")
    assert invalid.error_id == first_error and shell.form is invalid
    invalid.dismiss()
    pump(lambda: shell.form is None, "Could not close the project picker")
    # Enter can arrive before the first inspection callback reaches GTK.
    early = Create(shell)
    early.choose(str(repo / "missing"))
    early.create()
    assert early.busy and not early.title.is_sensitive()
    check_error(early, "Cannot open project")
    assert early.picking and early.selector.entry.is_sensitive()
    early.dismiss()
    pump(lambda: shell.form is None, "Could not close the project picker")
    keys("-M", "logo", "-k", "n", "-m", "logo", "-s", "250", "-k", "Return")
    pump(lambda: shell.form is None and shell.current and not shell.current.project, "Home failed")
    scratch = shell.current
    assert scratch and scratch.title == "Home 2"
    pump(
        lambda: any(
            w.get("focused") and w.get("app_id") == "kitty" for w in sway.windows(sway.query("get_tree"))
        ),
        "Home terminal missing",
    )
    keys("pwd > home-cwd", "-k", "Return")
    proof = Path.home() / "home-cwd"
    pump(lambda: written(proof), "Home terminal did not use the home directory")
    assert proof.read_text().strip() == str(Path.home())
    assert len(shell.sections["Active"].onscreen.get_children()) == 1
    assert scratch in Catalogue(environment.state).tasks
    keys("atowmctl lock && atowmctl title Scratch", "-k", "Return")
    pump(lambda: scratch.title == "Scratch", "Home terminal could not report a title")
    keys("-M", "logo", "-M", "shift", "-k", "n", "-m", "shift", "-m", "logo")
    pump(
        lambda: shell.current and shell.current is not scratch and not shell.current.project,
        "Quick Home failed",
    )
    quick = shell.current
    assert quick and not shell.form
    pump(lambda: sway.windows(sway.subtree(quick)), "Quick Home terminal missing")
    claim_control(quick)
    exercise_launcher(quick)
    pump(lambda: len(sway.windows(sway.subtree(quick))) == 2, "App launcher failed")
    first, second = sway.windows(sway.subtree(quick))
    keys("atowmctl lock >out 2>err; echo $? >rc", "-k", "Return")
    pump(lambda: written(Path.home() / "rc"), "Lock request never returned")
    assert (Path.home() / "rc").read_text().strip() == "1"
    assert not (Path.home() / "out").read_bytes()
    error = (Path.home() / "err").read_text()
    assert len(error.splitlines()) == 1 and "Another" in json.loads(error)["error"]
    sway.command(f"[con_id={first['id']}] focus")
    keys("atowmctl unlock", "-k", "Return")
    pump(lambda: quick.id not in shell.control.owners, "Initial terminal did not release control")
    sway.command(f"[con_id={second['id']}] focus")
    keys(
        """(atowmctl lock && trap 'atowmctl unlock' EXIT && atowmctl title Trapped) && touch trapped""",
        "-k",
        "Return",
    )
    pump((Path.home() / "trapped").exists, "Controller shell trap did not finish")
    assert quick.title == "Trapped" and quick.id not in shell.control.owners
    keys("atowmctl lock >out 2>err && atowmctl title Launched", "-k", "Return")
    pump(lambda: quick.title == "Launched", "Selected app could not take over")
    assert not (Path.home() / "out").read_bytes() and not (Path.home() / "err").read_bytes()
    keys("-M", "logo", "-k", "q", "-m", "logo")
    pump(lambda: len(sway.windows(sway.subtree(quick))) == 1, "Expected the first Home terminal")
    assert quick in shell.catalogue.tasks
    pump(lambda: not shell.control.lock_path(quick).exists(), "Closing Kitty left a lock behind")
    keys("atowm lock && atowmctl title Reclaimed", "-k", "Return")
    pump(lambda: quick.title == "Reclaimed", "Terminal could not reclaim the workspace")
    print("Controller conflict, explicit handoff, automatic release and reclaim passed")
    keys("-M", "logo", "-k", "q", "-m", "logo")
    pump(lambda: not sway.windows(sway.subtree(quick)), "Last Home window stayed open")
    assert shell.current is quick and quick in Catalogue(environment.state).tasks
    keys("-M", "logo", "-k", "Tab", "-m", "logo")
    pump(lambda: shell.current is scratch, "Super+Tab lost the previous Home workspace")
    shell.close_workspace(quick)
    pump(lambda: quick not in shell.catalogue.tasks, "Explicit Home close failed")
    assert quick not in Catalogue(environment.state).tasks and all(e.origin != quick.id for e in Catalogue(environment.state).history)
    saved = next(t for t in shell.catalogue.tasks if t.project)
    shell.change(saved, "pin")
    assert not shell.sections["Pinned"].header.get_active()
    hold("g")
    assert not shell.sections["Pinned"].header.get_active()
    hold("", "1")
    pump(lambda: shell.current == saved, "Folded workspace was not reachable")
    assert not shell.sections["Pinned"].header.get_active()
    assert len(shell.sections["Pinned"].onscreen.get_children()) == 1
    targets = shell.workspaces()
    number = targets.index(scratch) + 1
    assert number <= 9
    keys("-M", "logo", "-k", str(number), "-m", "logo")
    pump(lambda: shell.current is scratch, "Direct number skipped the Home desktop")
    keys("-M", "logo", "-k", "1", "-m", "logo")
    pump(lambda: shell.current == saved, "Direct number disagreed with the guide")
    hold("", "Down", "Escape")
    assert shell.current == saved
    hold("", "Down")
    pump(lambda: shell.current == targets[1], "Super release did not apply the preview")
    hold("", "Up")
    pump(lambda: shell.current == saved, "Could not switch back with Super+Up")
    print("Held workspace, pane and Home shortcuts passed")
    print("Keyboard navigation, worktree preview, creation and errors passed")


def exercise_waterfall() -> None:
    bars = shell.bars
    provider = shell.items["waterfall"]
    assert list(shell.items) == ["waterfall"]
    assert provider.current.label == "Offline"
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    actions = Gio.SimpleActionGroup()
    shortcut = Gio.SimpleAction.new_stateful("command-shortcut", None, GLib.Variant("s", ""))
    actions.add_action(shortcut)
    status = Gio.SimpleAction.new_stateful("status", None, GLib.Variant("(sb)", ("idle", False)))
    actions.add_action(status)
    opened: list[str] = []
    start = Gio.SimpleAction.new("start", None)
    for name in ("start", "disconnect", "signin", "settings"):
        action = start if name == "start" else Gio.SimpleAction.new(name, None)
        action.connect("activate", lambda a, _: opened.append(a.get_name()))
        actions.add_action(action)
    registration = bus.export_action_group(PATH, actions)
    owner = Gio.bus_own_name_on_connection(bus, NAME, Gio.BusNameOwnerFlags.DO_NOT_QUEUE)
    try:
        pump(lambda: provider.current.label == "Idle", "Missing initial Waterfall state")
        start.set_enabled(False)
        pump(lambda: not provider.current.enabled, "Start stayed enabled")
        start.set_enabled(True)
        pump(lambda: provider.current.enabled, "Start stayed disabled")
        expected: list[str] = []
        for phase, command in (
            ("signed-out", "signin"),
            ("listening", "start"),
            ("blocked", "settings"),
            ("idle", "start"),
            ("connecting", None),
            ("sharing", "disconnect"),
            ("stopping", None),
            ("idle", "start"),
        ):
            status.set_state(GLib.Variant("(sb)", (phase, True)))
            label = {"signed-out": "Login", "sharing": "Skydiving"}.get(phase, phase.title())
            pump(lambda: provider.current.label == label, "Waterfall state did not change")
            for bar in bars.views.values():
                button = bar.items["waterfall"]
                assert button.caption.get_text() == label
                assert button.get_sensitive() == (command is not None)
                assert bar.lamps[Source.SCREEN].active == (phase == "sharing")
                button.clicked()
                if command:
                    expected.append(command)
            pump(lambda: opened == expected, f"Unexpected actions for {phase}: {opened}")
        status.set_state(GLib.Variant("(sb)", ("sharing", False)))
        pump(lambda: provider.current.label == "Skydiving", "Second share missing")
        for accelerator, label in (
            ("<Super><Shift>k", "Super+Shift+K"),
            ("<Super><Shift>Return", "Super+Shift+Return"),
            ("<Control><Alt>k", "Ctrl+Alt+K"),
            ("", None),
            ("<Super><Shift>k", "Super+Shift+K"),
            ("; exit", None),
            ("<Control><Alt>k", "Ctrl+Alt+K"),
        ):
            shortcut.set_state(GLib.Variant("s", accelerator))
            pump(
                lambda: bool(provider.shortcuts)
                and dict((action, key) for key, action in provider.shortcuts[1]).get("Send a prompt") == label,
                f"Prompt shortcut did not change to {label}",
            )
        # Losing Skydive must not extinguish a separate PipeWire recording.
        shell.system.capture.publish(Ready(frozenset([Source.SCREEN])))
        mic = Gio.SimpleAction.new_stateful("mic", None, GLib.Variant("s", "unmuted"))
        actions.add_action(mic)
        for value in ("unmuted", "muted", "unmuted", "disabled", "muted"):
            mic.set_state(GLib.Variant("s", value))
            hint = f"Skydive microphone  ·  {value.capitalize()}"
            pump(lambda: hint in provider.current.tooltip, "Stale Skydive microphone state")
            assert provider.current.sources == {Source.SCREEN}
            for bar in bars.views.values():
                button = bar.items["waterfall"]
                assert button.caption.get_text() == "Skydiving"
                image = button.icon
                if value == "muted":
                    assert isinstance(image, glyphs.Icon) and image.get_visible()
                    assert image.size == glyphs.STATUS_GRID
                    assert image.get_style_context().get_color(image.get_state_flags()) == (
                        button.get_style_context().get_color(button.get_state_flags())
                    )
                else:
                    assert image is None
        status.set_state(GLib.Variant("(sb)", ("stopping", False)))
        pump(lambda: provider.current.label == "Stopping", "Missing stop while muted")
        assert all(bar.items["waterfall"].icon is None for bar in bars.views.values())
        status.set_state(GLib.Variant("(sb)", ("sharing", False)))
        pump(lambda: provider.current.label == "Skydiving", "Missing muted session")
        assert all(bar.items["waterfall"].icon is not None for bar in bars.views.values())
        actions.remove_action("mic")
        pump(lambda: "Skydive microphone" not in provider.current.tooltip, "Stale microphone hint")
        assert all(bar.items["waterfall"].icon is None for bar in bars.views.values())
    finally:
        Gio.bus_unown_name(owner)
        bus.unexport_action_group(registration)
    pump(lambda: provider.current.label == "Offline", "Stale Waterfall status")
    assert provider.shortcuts and "Send a prompt" not in dict(provider.shortcuts[1]).values()
    assert all(bar.lamps[Source.SCREEN].active for bar in bars.views.values())
    shell.system.capture.publish(Failed("PipeWire unavailable"))
    assert all(not bar.lamps[Source.SCREEN].active for bar in bars.views.values())
    print("Waterfall status actions, transitions and provider loss passed")


def exercise_live_scaling(monitor: Gdk.Monitor) -> None:
    def resize(scale: float, height: int) -> None:
        width = round(1440 / scale)
        sway.command(f"output HEADLESS-2 mode 1440x900 scale {scale} position -{width} 0")
        pump(lambda: monitor.get_geometry().height == height, "Logical output height did not change")

    def fits(child: Gtk.Widget, parent: Gtk.Widget, height: int) -> bool:
        pos = child.translate_coordinates(parent, 0, 0)
        return bool(pos and pos[1] >= 0 and pos[1] + child.get_allocated_height() <= height)

    resize(1.25, 720)
    stack = shell.notifications.previews
    with patch.object(stack.feed, "policy", Policy(visible=6, timeout=30)):
        ids = [shell.notifications.push(Notice("Scale", f"Build {i}", "Finished")) for i in range(12)]
        pump(lambda: len(stack.cards) == 6 and stack.window.get_allocated_height() > 514, "Short stack")
        resize(1.75, 514)
        pump(
            lambda: len(stack.cards) == 4 and stack.window.get_allocated_height() <= 514 - 30,
            "Preview stack did not shrink",
        )
        resize(1.25, 720)
        pump(lambda: list(stack.cards) == ids[:6], "Queued previews did not return")
        stack.hide()

    shell.action("inbox")
    inbox = shell.prompt
    assert isinstance(inbox, Inbox)
    inbox.select(8)
    selected = inbox.by_id[inbox.selected]
    pump(lambda: selected.get_mapped() and inbox.scroll.get_allocated_height() > 350, "Inbox too short")
    resize(1.75, 514)
    pump(
        lambda: inbox.scroll.get_allocated_height() < 300
        and fits(selected, inbox.scroll, inbox.scroll.get_allocated_height()),
        "Inbox selection scrolled out of view",
    )
    assert inbox.by_id[inbox.selected] == selected
    inbox.dismiss()
    pump(lambda: shell.prompt is None, "Inbox stayed open")
    for ident in ids:
        shell.notifications.remove(ident)

    resize(1.25, 720)
    shell.create()
    form = shell.form
    assert form
    selector = form.selector
    selector.projects.extend(f"/project/{n}" for n in range(20))
    selector.filter()
    selector.rows.select(10)
    page = selector.page_size
    selector.browse_button.clicked()
    browser = form.browser
    assert browser
    pump(lambda: browser.select.get_mapped() and form.body.get_allocated_height() > 514, "No browser")
    resize(1.75, 514)
    pump(lambda: fits(browser.select, form.window, 514), "Folder chooser actions off screen")
    form.show_picker()
    pump(lambda: selector.go.get_mapped() and fits(selector.go, form.window, 514), "Picker off screen")
    assert selector.page_size < page and selector.index == 10
    resize(1.25, 720)
    pump(lambda: selector.page_size == page and selector.index == 10, "Project picker lost its place")
    form.dismiss()
    pump(lambda: shell.form is None, "Picker stayed open")

    shell.action("help")
    help_dialog = shell.help
    assert help_dialog
    pump(lambda: help_dialog.body.get_allocated_width() == 588, "Help did not open")
    for width, frame in ((1439, 719), (1440, 720), (1800, 828), (1440, 720), (1439, 719)):
        sway.command(f"output HEADLESS-2 mode {width}x720 scale 1 position -{width} 0")
        pump(lambda: help_dialog.body.get_allocated_width() == frame, "Help did not resize")
        assert help_dialog.columns.get_homogeneous() == (frame >= 720)
    resize(1.75, 514)
    pump(lambda: help_dialog.body.get_allocated_width() == 588, "Help did not reflow")
    assert help_dialog.window.get_focus() == help_dialog.close
    help_dialog.dismiss()
    pump(lambda: shell.help is None and not stack.feed.paused, "Help stayed open")

    shell.action("controls")
    panel = shell.prompt
    assert isinstance(panel, Controls)
    pump(lambda: panel.body.get_allocated_width() == 588, "Controls did not open")
    height = panel.volume.get_allocated_height()
    sway.command("output HEADLESS-2 mode 1280x720 scale 1.75 position -731 0")
    pump(
        lambda: panel.window.get_allocated_height() == 411 and panel.body.get_allocated_height() <= 391,
        "Controls did not fit the short display",
    )
    check_centered(panel)
    assert panel.volume.get_allocated_height() == height and panel.window.get_focus() == panel.quiet
    # With the sidebar expanded, leave just 341px for the top bar.
    sway.command("output HEADLESS-2 mode 1024x768 position -585 0")
    bar = shell.bars.views[monitor]
    pump(
        lambda: bar.window.get_allocated_width() == 585 - rail.WIDTH
        and panel.body.get_allocated_width() == 585 - 32,
        "Clock or controls clipped on the narrow display",
    )
    assert bar.clock and not bar.clock.get_layout().is_ellipsized()
    assert bar.controls.get_allocated_width() == bar.inbox.get_allocated_width() == 30
    for width in (480, 478, 360, 478, 480):
        sway.command(f"output HEADLESS-2 mode {width * 3 // 2}x900 scale 1.5 position -{width} 0")
        pump(lambda: panel.body.get_allocated_width() == width - 32, "Controls lost their gutter")
        assert panel.stack.get_style_context().has_class("narrow") == (width < 480)
        assert panel.stack.get_preferred_width()[0] <= width - 34
        assert not panel.hint.get_layout().is_ellipsized()
    resize(1.25, 720)
    pump(lambda: panel.body.get_allocated_width() == 588, "Controls stayed narrow")
    assert not bar.items["waterfall"].caption.get_layout().is_ellipsized()
    panel.dismiss()
    pump(lambda: shell.prompt is None, "Controls stayed open")

    shell.action("power")
    picker = shell.prompt
    assert isinstance(picker, power.PowerMode)
    sizes = ((1152, 400), (1320, 440), (1600, 480))
    for width, frame in (*sizes, *reversed(sizes[:-1]), (360, 328), (1152, 400)):
        sway.command(f"output HEADLESS-2 mode {width * 3 // 2}x900 scale 1.5 position -{width} 0")
        pump(lambda: picker.body.get_allocated_width() == frame, "Compact picker did not resize")
        assert "Select" in picker.hints.get_text() and not picker.hints.get_layout().is_ellipsized()
    picker.dismiss()
    pump(lambda: shell.prompt is None, "Power picker stayed open")
    resize(1.25, 720)


def exercise_scaling(first: Gdk.Monitor, second: Gdk.Monitor) -> None:
    # Change the logical extent as well as the buffer scale. Keep the right
    # edge of the scaled monitor at x=0 throughout.
    primary, secondary = (shell.bars.views[m].window for m in (first, second))
    sway.command("focus output HEADLESS-2")
    pump(lambda: shell.focused_monitor == second, "Focus did not cross to the scaled display")
    stack = shell.notifications.previews
    stack.hide()
    with subprocess.Popen(["kitty", "--title", "Mixed DPI", "bash", "--norc"]) as client:

        def window() -> sway.Node:
            return next(
                (w for w in sway.windows(sway.query("get_tree")) if w.get("pid") == client.pid),
                sway.Node(),
            )

        try:
            pump(lambda: (w := window()) and w["deco_rect"]["height"], "Missing client title")
            node = window()
            title_height = node["deco_rect"]["height"]
            for scale, width, height in ((1.25, 1344, 840), (1.5, 1120, 700), (1.75, 960, 600)):
                sway.command(f"output HEADLESS-2 mode 1680x1050 scale {scale} position -{width} 0")
                pump(
                    lambda: (
                        second.get_geometry().width == width
                        and secondary.get_allocated_width() == width - rail.WIDTH
                        and shell.window.get_allocated_height() == height
                        and secondary.get_scale_factor() == shell.window.get_scale_factor() == 2
                    ),
                    f"Incorrect shell geometry at {scale}",
                )
                assert primary.get_scale_factor() == 1 and primary.get_allocated_width() == 1440
                assert secondary.get_allocated_height() == primary.get_allocated_height() == 30
                assert shell.window.get_allocated_width() == rail.WIDTH
                shell.action("apps")
                dialog = shell.prompt
                assert isinstance(dialog, Launcher)
                pump(
                    lambda: dialog.body.get_opacity() == 1 and dialog.window.get_scale_factor() == 2,
                    "Launcher did not open",
                )
                check_centered(dialog)
                assert dialog.window.get_allocated_width() == width
                assert dialog.body.get_allocated_height() <= height
                row = dialog.rows.entries[0][1].get_child()
                assert isinstance(row, Gtk.Box)
                icon = row.get_children()[0]
                assert isinstance(icon, Gtk.Image) and icon.get_scale_factor() == 2
                assert icon.get_allocated_width() == icon.get_pixel_size()
                if scale == 1.75:
                    # A live change must also refit an already open picker.
                    before = dialog.limit
                    sway.command("output HEADLESS-2 scale 1.5 position -1120 0")
                    pump(lambda: dialog.limit > before, "Picker retained its old height limit")
                    sway.command("output HEADLESS-2 scale 1.75 position -960 0")
                    pump(lambda: dialog.limit == before, "Picker no longer fits the output")
                dialog.dismiss()
                pump(lambda: shell.prompt is None and not stack.feed.paused, "Launcher stayed open")
                ident = shell.notifications.push(Notice("Build", "Finished", "All tests passed"))
                pump(
                    lambda: (
                        ident in stack.cards
                        and stack.cards[ident].widget.get_allocated_width() > 1
                        and stack.window.get_scale_factor() == 2
                    ),
                    "Missing scaled notification",
                )
                assert Layer.get_monitor(stack.window) == second
                assert stack.cards[ident].widget.get_allocated_width() == NOTICE.width
                shell.notifications.remove(ident)

                for output, monitor in (("HEADLESS-1", first), ("HEADLESS-2", second)):
                    sway.command(f"[con_id={node['id']}] move container to output {output}, focus")
                    pump(
                        lambda: shell.focused_monitor == monitor and window().get("focused"),
                        "Move failed",
                    )
                    moved = window()
                    assert moved["id"] == node["id"] and moved["deco_rect"]["height"] == title_height
                    assert (moved["rect"]["x"] < 0) == (monitor == second)
        finally:
            client.terminate()
    pump(lambda: not window(), "Mixed-DPI client stayed mapped")
    with patch.dict(shell.catalogue.appearance, motion=False):
        exercise_live_scaling(second)
    sway.command("output HEADLESS-2 mode 1280x720 scale 1 position -1280 0")
    pump(lambda: shell.window.get_scale_factor() == 1, "Sidebar retained high-DPI buffers")
    print("Fractional scaling and window moves passed")


def exercise_displays() -> None:
    display = shell.window.get_display()
    first = display.get_monitor(0)
    assert first is not None
    original = shell.current
    assert original
    sway.command("output HEADLESS-1 position 0 0")
    bars = shell.bars
    primary = bars.views[first]
    feed = shell.notifications.feed
    before = feed.unread.current
    notice = feed.push(Notice("Build", "Complete", "", internal=True), preview=False)
    sway.command("create_output")
    pump(lambda: display.get_n_monitors() == 2, "No second monitor")
    second = display.get_monitor(1)
    assert second is not None
    pump(lambda: second in bars.views, "No status bar on the new output")
    secondary = bars.views[second]
    for bar in (primary, secondary):
        assert bar.bell.unread and f"{before + 1} unread" in (bar.inbox.get_tooltip_text() or "")
    feed.remove(notice)
    for bar in (primary, secondary):
        assert bar.bell.unread == bool(before)
        assert f"{before} unread" in (bar.inbox.get_tooltip_text() or "")
    shell.system.capture.publish(Ready(frozenset([Source.MIC])))
    assert primary.lamps[Source.MIC].active and secondary.lamps[Source.MIC].active
    shell.system.capture.publish(Failed("PipeWire unavailable"))
    assert primary.clock is not None and secondary.clock is not None
    assert primary.clock.get_text() == secondary.clock.get_text()
    # A display change between timer ticks must refresh retained surfaces too.
    with patch("atowm.status.topbar.time.localtime", return_value=time.strptime("23:59", "%H:%M")):
        bars.sync({first, second})
        assert primary.clock.get_text() == secondary.clock.get_text() == "23:59"
    with patch("atowm.status.topbar.time.time", return_value=123.25), patch.object(
        GLib, "timeout_add", wraps=GLib.timeout_add
    ) as timer:
        bars.refresh_clocks()
        timer.assert_called_once_with(56750, bars.tick)
    shell.system.signal("org.freedesktop.login1.Manager", "PrepareForSleep", GLib.Variant("(b)", (False,)))
    assert primary.clock.get_text() == time.strftime("%H:%M")
    assert primary.network.name.get_text() == secondary.network.name.get_text()
    # A lookup failure on two monitors is one temporary event. Neither
    # stale signal bars nor a technical error belong in the network label.
    link, feed = shell.system.link, shell.notifications.feed
    original_link = link.current
    link.publish(Ready((links.Link("Studio", 72), "wlan0", "10.0.0.1")))
    before = feed.serial
    link.publish(Failed("Resource temporarily unavailable"))
    notice = feed.history[before + 1]
    assert notice.transient and notice.body == "Resource temporarily unavailable"
    assert notice.id in feed.queue
    link.publish(Failed("Permission denied"))
    assert feed.serial == before + 1
    for bar in (primary, secondary):
        assert not bar.network.name.get_text()
        assert not bar.network.name.get_tooltip_text()
        assert not bar.network.name.get_accessible().get_name()
        assert not bar.network.signal.get_visible()
    link.publish(Ready((links.Link("Offline"), "", "")))
    assert notice.id not in feed.history and notice.id not in feed.queue
    assert primary.network.name.get_text() == secondary.network.name.get_text() == "Offline"
    assert primary.network.name.get_tooltip_text() == "Offline"
    feed.quiet.publish(True)
    assert primary.bell.quiet and secondary.bell.quiet
    link.publish(Failed("Service unavailable"))
    assert feed.serial == before + 2 and feed.serial not in feed.history
    feed.quiet.publish(False)
    link.publish(original_link)
    # The headless PipeWire reconnect loop must not clear simulated capture
    # while these checks pump GTK for device changes and Waterfall events.
    with patch.object(shell.system.monitor, "notify"):
        exercise_capture_controls()
        exercise_battery()
        exercise_waterfall()

    def check_bars(first_width: int, second_width: int) -> None:
        pump(
            lambda: (
                primary.window.get_allocated_width() == first_width
                and secondary.window.get_allocated_width() == second_width
            ),
            "Status bars did not follow the sidebar",
        )
        assert Layer.get_monitor(primary.window) == first
        assert Layer.get_monitor(secondary.window) == second
        height = primary.window.get_allocated_height()
        assert height == secondary.window.get_allocated_height()
        workspaces = [w for w in sway.query("get_workspaces") if w["visible"]]
        assert len(workspaces) == 2 and all(w["rect"]["y"] == height + 5 for w in workspaces)

    sway.command("output HEADLESS-2 mode 1280x720 position -1280 0")
    pump(lambda: Layer.get_monitor(shell.window) == second, "Rail did not follow leftmost output")
    check_bars(1440, 1280 - rail.WIDTH)
    exercise_scaling(first, second)
    check_bars(1440, 1280 - rail.WIDTH)
    sway.command("focus output HEADLESS-1")
    secondary.controls.clicked()
    controls = shell.prompt
    assert isinstance(controls, Controls) and Layer.get_monitor(controls.window) == second
    controls.dismiss()
    pump(lambda: shell.prompt is None, "Second monitor's controls did not dismiss")
    secondary.inbox.clicked()
    inbox = shell.prompt
    assert isinstance(inbox, Inbox) and Layer.get_monitor(inbox.window) == second
    inbox.dismiss()
    pump(lambda: shell.prompt is None, "Second monitor's inbox did not dismiss")
    shell.action("apps")
    assert isinstance(shell.prompt, Launcher) and Layer.get_monitor(shell.prompt.window) == first
    shell.action("apps")
    pump(lambda: shell.prompt is None, "Second Super+D did not dismiss the launcher")
    shell.action("apps")
    keys("-k", "Tab", "-k", "Return")
    pump(lambda: shell.prompt is None, "Could not close the launcher from the keyboard")
    shell.toggle()
    pump(lambda: shell.window.get_allocated_width() == chrome.GRIP_WIDTH, "Rail stayed open")
    keys("-M", "logo", "-k", "space", "-m", "logo")
    picker = shell.prompt
    assert isinstance(picker, Switcher)
    assert Layer.get_monitor(picker.window) == first
    assert picker.window.get_allocated_width() == 1440
    assert any(not t.project and t.title == "Scratch" for t in picker.targets)
    start = picker.index
    keys("-k", "Down")
    assert picker.index == (start + 1) % len(picker.matches)
    keys("-k", "Up")
    assert picker.index == start
    keys("nonexistent target")
    assert not picker.matches
    keys("-k", "Escape")
    pump(lambda: shell.prompt is None, "Switcher did not dismiss")
    assert shell.current == original
    shell.action("switch")
    hold("p")
    assert shell.prompt is None and shell.current == original
    shell.action("workspaces")
    guide = shell.guide
    assert guide and Layer.get_monitor(guide.window) == second
    assert set(guide.surfaces) == {first, second}
    assert guide.window.heading.get_margin_start() == rail.WIDTH
    pump(
        lambda: all(s.heading.get_mapped() for s in guide.surfaces.values()),
        "A monitor retained its normal status bar",
    )
    assert len(guide.badges) == min(9, len(guide.targets))
    guide.close()
    assert all(not s.heading.get_mapped() for s in guide.surfaces.values())
    assert shell.window.get_allocated_width() == chrome.GRIP_WIDTH
    task = Task(uid(), "Cold start", str(Path.home()), str(Path.home()), ["kitty"])
    shell.catalogue.tasks.append(task)
    shell.change(task, "snooze")
    sway.command("focus output HEADLESS-2")
    pump(
        lambda: not shell.current.project and shell.output(shell.current) == "HEADLESS-2",
        "New output did not receive a Home workspace",
    )
    home = shell.current
    shell.action("home")
    extra = shell.current
    pump(lambda: sway.windows(sway.subtree(extra)), "Second output terminal did not open")
    shell.open(original)
    shell.close_workspace(extra)
    pump(lambda: extra not in shell.catalogue.tasks, "Second output workspace did not close")
    assert shell.current is original and shell.visible[sway.workspace(original)] == "HEADLESS-1"
    assert len(shell.visible) == 2 and not sway.subtree(extra)
    assert shell.output(home) == "HEADLESS-2", "Closing stole a workspace from another output"
    assert set(shell.visible) <= {sway.workspace(t) for t in shell.catalogue.tasks}
    sway.command("focus output HEADLESS-2")
    pump(lambda: shell.output(shell.current) == "HEADLESS-2", "Second output lost its workspace")
    shell.open(home)
    assert not sway.windows(sway.subtree(home))
    keys("-M", "logo", "-k", "Return", "-m", "logo")
    pump(lambda: sway.windows(sway.subtree(home)), "Explicit Home terminal did not open")
    keys("-M", "logo", "-k", "space", "-m", "logo", "-s", "250", "cold")
    picker = shell.prompt
    assert isinstance(picker, Switcher) and Layer.get_monitor(picker.window) == second
    check_centered(picker)
    assert picker.matches == [task]
    keys("-k", "Return")
    pump(lambda: shell.current is task, "Switcher did not select the empty workspace")
    assert not sway.windows(sway.subtree(task)) and task.id not in shell.control.owners
    keys("-M", "logo", "-k", "Return", "-m", "logo")
    pump(lambda: sway.windows(sway.subtree(task)), "Explicit project terminal did not open")
    claim_control(task)
    assert task.section == "Active" and shell.window.get_allocated_width() == chrome.GRIP_WIDTH
    assert sway.subtree(task)["rect"]["x"] == -1280 + 5
    keys("-M", "logo", "-k", "space", "-m", "logo", "-s", "250", original.title, "-k", "Return")
    pump(lambda: shell.current == original, "Switcher did not focus existing task")
    assert sway.subtree(original)["rect"]["x"] == 5
    # Two outputs can be selected simultaneously in a folded three-task section.
    shell.toggle()
    pump(lambda: shell.window.get_allocated_width() == rail.WIDTH, "Sidebar did not expand")
    working = shell.sections["Working"]
    if working.header.get_active():
        working.header.clicked()
    shell.change(original, "pin")
    third = Task(uid(), "Background", task.project, task.cwd, ["kitty"])
    shell.catalogue.tasks.append(third)
    for member in (original, task, third):
        shell.change(member, "working")
    assert not working.header.get_active() and working.count.get_text() == "03"
    pump(
        lambda: (
            len(working.onscreen.get_children()) == 2
            and all(row.get_mapped() for row in working.onscreen.get_children())
        ),
        "Fold hid a visible workspace",
    )
    assert len(working.rows.get_children()) == 1 and not working.scroll.get_visible()
    assert shell.visible[sway.workspace(original)] == "HEADLESS-1"
    assert shell.visible[sway.workspace(task)] == "HEADLESS-2"
    styles = shell.monitors.styles.copy()
    assert styles["HEADLESS-1"] != styles["HEADLESS-2"]

    def check_selection(secondary: list[bool]) -> None:
        rows = working.onscreen.get_children()
        assert all(row.get_style_context().has_class("selected") for row in rows)
        assert [row.get_style_context().has_class("secondary-output") for row in rows] == secondary

    check_selection([False, True])
    exercise_placement(task, visible=True)
    mounted = working.onscreen.get_children()
    sway.command("focus output HEADLESS-2")
    pump(lambda: shell.current == task, "Keyboard focus did not move")
    assert working.onscreen.get_children() == mounted
    check_selection([True, False])
    working.header.clicked()
    pump(lambda: working.fold.value == 1, "Working did not expand")
    # Two monitors fill the configured limit. Keep one row fixed and let
    # the other scroll to expose the third workspace without growing the rail.
    assert working.onscreen.get_children() == mounted[:1]
    assert working.rows.get_children()[0] == mounted[1]
    view = working.scroll.get_vadjustment()
    pump(
        lambda: view.get_upper() > view.get_page_size() == mounted[1].get_allocated_height(),
        "No scroll slot when on-screen workspaces filled Working",
    )
    view.set_value(view.get_upper())
    assert view.get_value() > 0
    working.header.clicked()
    working.header.clicked()
    assert view.get_value() == 0, "Reopening hid the visible workspace in the scroll slot"
    working.header.clicked()
    assert working.onscreen.get_children() == mounted
    shell.toggle()
    pump(lambda: shell.window.get_allocated_width() == chrome.GRIP_WIDTH, "Sidebar did not collapse")
    sway.command("output HEADLESS-2 position 1440 0")
    pump(lambda: Layer.get_monitor(shell.window) == first, "Rail did not follow rearrangement")
    check_bars(1440, 1280)
    sway.command("output HEADLESS-2 position -1280 0")
    pump(lambda: Layer.get_monitor(shell.window) == second, "Rail did not return to left")
    sway.command("focus output HEADLESS-2")
    keys("-M", "logo", "-k", "space", "-m", "logo")
    assert isinstance(shell.prompt, Switcher)
    assert {shell.output(t) for t in shell.prompt.targets if shell.output(t)} == {
        "HEADLESS-1",
        "HEADLESS-2",
    }
    assert shell.prompt.matches[shell.prompt.index] is task
    # The workspace will migrate to the remaining output before this app maps.
    # No late fallback to either workspace on that output is allowed.
    anchor = sway.windows(sway.subtree(task))[0]["id"]
    delayed = "until test -e unplugged; do sleep .02; done; exec placement-probe unplug-log"
    pending = shell.window_request(
        task, {"op": "tab", "anchor": anchor, "command": ["bash", "-c", delayed]}
    )
    assert isinstance(pending, concurrent.futures.Future)
    sway.command("output HEADLESS-2 disable")
    pump(lambda: display.get_n_monitors() == 1, "Output removal missed")
    (Path(task.cwd) / "unplugged").touch()
    pump(pending.done, "Unplugged launch did not finish")
    assert isinstance(pending.exception(), ValueError)
    pump(lambda: Layer.get_monitor(shell.window) == first, "Rail did not survive unplug")
    pump(lambda: shell.prompt is None, "Disconnected output kept keyboard focus")
    assert bars.views == {first: primary}
    pump(lambda: primary.window.get_allocated_width() == 1440, "Bar did not survive unplug")
    print("Per-monitor status bars, shared indicators, local inbox and hotplug passed")
    shell.toggle()
    pump(lambda: shell.window.get_allocated_width() == rail.WIDTH, "Rail did not expand")
    pump(lambda: len(working.onscreen.get_children()) == 1, "Unplug left a stale selection")
    assert shell.monitors.styles == styles
    assert all(row in working.onscreen.get_children() + working.rows.get_children() for row in mounted)
    assert not working.header.get_active() and len(working.rows.get_children()) == 2
    print("Concurrent selections, folding, output colors and focus passed")
    print("Leftmost rail, collapsed edge, focused switcher and cross-monitor launch passed")


def exercise_live_batches() -> None:
    # No main-loop turn between edits. Exercise jumps, filtering, replacement
    # and immediate dismissal while the first frame is still pending.
    saved = [
        Launch(
            uid(), f"Saved {i}", "", f"/tmp/collection/{i}", ["kitty"], branch="main" if i % 2 else ""
        )
        for i in range(48)
    ]
    with patch.object(shell.catalogue, "history", saved):
        shell.action("history")
        history = shell.prompt
        assert isinstance(history, History) and history.filling
        assert len(history.rows.entries) < len(history.matches) == len(saved)
        first = history.rows.entries[0][1]
        history.select(-1)
        assert history.matches[history.index] is saved[-1]
        assert isinstance(history.rows.entries[-1][1].get_child(), WorkspaceRow)
        assert history.rows.entries[24][1].get_child() is None
        history.entry.set_text("/tmp/collection/47")
        assert history.matches == [saved[-1]]
        history.entry.set_text("")
        assert history.rows.entries[0][1] is first
        history.entry.set_text("missing")
        replacement = Launch(saved[0].origin, "Replacement", "", "/tmp/new", ["kitty"])
        saved[0] = replacement
        history.refresh()
        history.entry.set_text("")
        assert history.rows.entries[0][1] is not first
        history.entry.set_text("replacement")
        assert history.matches == [replacement]
        history.dismiss()
        assert not history.rows.entries and not history.rows.filtered
    owner = weakref.ref(history)
    del history, first
    gc.collect()
    pump(lambda: owner() is None, "An unfinished row callback retained History")

    with patch.object(shell.catalogue, "history", saved):
        shell.action("history")
        history = shell.prompt
        assert isinstance(history, History)
        view = history.scroll.get_vadjustment()
        pump(
            lambda: not history.filling and history.rows.entries[-1][1].get_allocated_height() > 1,
            "History did not fill",
        )
        middle = history.rows.entries[24][1]
        assert middle.get_child() is None
        height = view.get_upper()
        view.set_value(middle.get_allocation().y)
        pump(lambda: isinstance(middle.get_child(), WorkspaceRow), "Scrolled row was empty")
        assert history.index == 0 and view.get_upper() == height
        assert middle.get_preferred_height()[1] == middle.get_allocated_height()
        branch = history.rows.entries[25][1]
        assert branch.get_preferred_height()[1] == branch.get_allocated_height()
        history.entry.set_text("/tmp/collection/46")
        assert history.matches == [saved[46]]
        assert isinstance(history.rows.entries[0][1].get_child(), WorkspaceRow)
        history.dismiss()

    task = Task(uid(), "Batch candidate", "", str(Path.home()), ["kitty"])
    with patch.object(shell.catalogue, "tasks", [*shell.catalogue.tasks, task]):
        shell.action("switch")
        switch = shell.prompt
        assert isinstance(switch, Switcher)
        switch.entry.set_text("candidate")
        original = switch.rows.entries[0][1]
        switch.entry.set_text("missing")
        task.update("title", "Changed candidate")
        switch.refresh()
        switch.entry.set_text("candidate")
        changed = switch.rows.entries[0][1]
        assert changed is not original
        content = changed.get_child()
        assert isinstance(content, WorkspaceRow) and content.title.get_text() == task.title
        switch.refresh()
        assert switch.rows.entries[0][1] is changed
        task.update("attention", "Please review")
        switch.refresh()
        assert switch.rows.entries[0][1] is not changed and switch.matches == [task]
        switch.dismiss()

    center = shell.notifications
    ids = [
        center.feed.push(Notice("Batch", f"Job {i:02}", "Report", internal=True), preview=False)
        for i in range(40)
    ]
    center.open()
    inbox = shell.prompt
    assert isinstance(inbox, Inbox) and inbox.filling
    assert len(inbox.by_id) < len(ids)
    inbox.select(39)
    assert inbox.selected == ids[0] and center.feed.history[ids[0]].read
    assert not center.feed.history[ids[1]].read
    old = inbox.by_id[ids[4]]
    retained = inbox.by_id[ids[3]]
    inbox.entry.set_text("job 2")
    assert not old.get_visible()
    center.feed.push(Notice("Batch", "Changed", "", internal=True), replace=ids[4], preview=False)
    center.changed()
    assert ids[4] not in inbox.by_id
    inbox.entry.set_text("")
    pump(lambda: not inbox.filling, "Inbox batches did not finish")
    assert inbox.by_id[ids[4]] is not old and inbox.by_id[ids[3]] is retained
    rows = [child for child in inbox.rows.get_children() if child.get_visible()]
    assert rows == [inbox.by_id[i] for i in inbox.ids]
    assert all(inbox.by_id[i].index == n for n, i in enumerate(inbox.ids))
    view = inbox.scroll.get_vadjustment()
    pump(lambda: view.get_upper() > view.get_page_size() + 600, "Inbox did not scroll")
    view.set_value(600)
    inbox.reveal()
    assert view.get_value() == 600
    inbox.dismiss()
    for ident in ids:
        center.feed.remove(ident)
    center.changed()
    print("Live updates, selection, row reuse and early batched dismissal passed")


def exercise_pickers() -> None:
    original = shell.catalogue.history
    tasks = shell.catalogue.tasks
    argv = ["kitty", "--title", "Build output\n" + "details " * 20]
    sample = Task(uid(), "A long workspace title " * 6, "/tmp/example", "/tmp/example", argv)
    sample.update("working")
    tasks.append(sample)
    shell.sidebar()
    shell.catalogue.history = [
        Launch.from_task(sample, title=f"Result {i}", branch=f"feature/row-{i}") for i in range(16)
    ]
    geometry = []
    for action in ("switch", "history"):
        shell.action(action)
        picker = shell.prompt
        assert isinstance(picker, (History, Switcher))
        pump(
            lambda: picker.transition.value == 1 and picker.scroll.get_allocated_width() > 1,
            "Picker not ready",
        )
        check_centered(picker)
        keys("-k", "Tab")
        assert picker.window.get_focus() is (
            picker.submit if isinstance(picker, History) else picker.close
        )
        keys("-M", "shift", "-k", "Tab", "-m", "shift")
        assert picker.window.get_focus() is picker.entry
        full = picker.body.get_allocated_height()
        if isinstance(picker, Switcher):
            row = picker.content(shell.current)
            group = row.metadata.get_children()[-1]
            current = row.headline.get_children()[-1]
            assert isinstance(group, Gtk.Label) and group.get_text() == shell.current.section.upper()
            assert isinstance(current, Gtk.Label) and current.get_text() == "Current"
            row.destroy()
            picker.entry.set_text("long workspace")
        else:
            keys("-k", "Page_Down")
            assert picker.index == picker.page_size
            assert picker.scroll.get_vadjustment().get_value() > 0
            picker.entry.set_text("feature/row-12")
            assert picker.matches == [shell.catalogue.history[12]]
            layout = picker.command.get_layout()
            assert layout.get_line_count() == 1 and layout.is_ellipsized()
            command = picker.command.get_text()
            picker.accept()
            check_error(picker, "Cannot open project")
            assert "Directory not found" in shell.notifications.feed.history[picker.error_id].body
            assert picker.command.get_text() == command
        pump(
            lambda: (
                picker.scroll.resize_motion.tick is None and picker.rows.get_allocated_height() < 100
            ),
            "Search did not reduce the list",
        )
        check_centered(picker)
        small = picker.body.get_allocated_height()
        assert small < full
        assert picker.position.get_text() == "1/1"
        entry = picker.entry.get_allocation()
        view = picker.scroll.get_allocation()
        assert (view.x, view.width) == (entry.x, entry.width)
        selected = picker.rows.get_selected_row()
        assert selected is not None
        content = selected.get_child()
        assert isinstance(content, WorkspaceRow)
        assert content.project.get_text() == "example"
        check_leading(content.project, content.title)
        if isinstance(picker, Switcher):
            _, status, group = content.metadata.get_children()
            assert isinstance(group, Gtk.Label) and group.get_text() == "WORKING"
            assert isinstance(status, Gtk.Box)
            icon, timer = status.get_children()
            assert icon.get_accessible().get_name() == "Working"
            assert isinstance(timer, Gtk.Label) and shell.activity.clocks[timer] is sample
        geometry.append(
            (
                entry.x,
                entry.y - picker.body.get_allocation().y,
                entry.width,
                picker.scroll.get_allocation().y - entry.y,
                content.project.translate_coordinates(selected, 0, 0),
                content.title.translate_coordinates(selected, 0, 0),
            )
        )
        picker.entry.set_text("")
        pump(
            lambda: small < picker.body.get_allocated_height() < full,
            "Results did not expand gradually",
        )
        check_centered(picker)
        # Reverse the expansion before it completes.
        picker.entry.set_text("no matching rows")
        assert not picker.matches and picker.rows.get_selected_row() is None
        assert not picker.position.get_text()
        pump(lambda: picker.scroll.resize_motion.tick is None, "Empty results never settled")
        check_centered(picker)
        assert picker.body.get_allocated_height() < full
        picker.dismiss()
        pump(lambda: shell.prompt is None, "Picker did not close")
    assert geometry[0] == geometry[1], geometry
    tasks.remove(sample)
    shell.catalogue.history = original
    shell.sidebar()
    print("Switcher and history alignment, scrolling, branch search and empty results passed")


def exercise_preview_lifetime(send: Callable[..., int]) -> None:
    center = shell.notifications
    stack, feed = center.previews, center.feed
    first = send("Before switching", "-t", "5000")
    item = feed.history[first]
    pump(lambda: item.remaining < item.duration, "Preview clock did not start")
    card, remaining = stack.cards[first], item.remaining
    original = shell.current
    before = shell.catalogue.tasks.copy()
    sway.command("workspace preview-test")
    with (
        patch.object(sway, "adopt", side_effect=ValueError("Rename failed")),
        patch.object(shell.notifications, "error") as report,
    ):
        shell.sync()
        report.assert_called_once_with("Could not adopt desktop", "Rename failed")
        assert shell.current is original and shell.catalogue.tasks == before
    pump(lambda: shell.current is not original and not shell.current.project, "Desktop was not adopted")
    assert shell.output(shell.current) == "HEADLESS-1"
    sway.command("workspace back_and_forth")
    pump(lambda: shell.current is original, "Workspace did not restore")
    assert stack.window.get_mapped() and stack.cards[first] is card and stack.timer
    assert 0 < item.remaining <= remaining

    # A normal switcher exit restores a partially spent preview without
    # replaying its entrance or giving it a new timeout.
    shell.action("switch")
    frozen = item.remaining
    assert not stack.timer and not stack.window.get_mapped()
    keys("-k", "Escape")
    pump(lambda: first in stack.cards, "Switcher lost the interrupted preview")
    assert stack.cards[first].typing.tick is None and stack.cards[first].visibility.value == 1
    assert 0 < item.remaining <= frozen

    shell.action("switch")
    switcher = shell.prompt
    assert isinstance(switcher, Switcher)
    frozen = item.remaining
    assert not stack.timer and not stack.window.get_mapped()
    second = send("While switching", "-t", "250", "-e")
    withdrawn = send("Withdrawn")
    assert center.withdraw(withdrawn)
    task = Task(uid(), "Build", "", "", [], attention="Review")
    center.attention(task)
    center.acknowledge(task)
    assert feed.queue == [first, second] and not stack.cards
    pump(lambda: switcher.transition.value == 1, "Switcher did not open")
    # Stay covered for longer than the transient's entire lifetime, then
    # replace the switcher with the keyboard guide and a creation dialog.
    keys("-s", "300")
    shell.action("workspaces")
    assert shell.guide and not shell.prompt
    late = send("While navigating")
    assert not stack.timer and not stack.window.get_visible()
    shell.action("new")
    form = shell.form
    assert form and not shell.guide
    form.notify_error("Invalid project", "Choose a directory")
    check_error(form, "Invalid project")
    assert list(stack.cards) == [form.error_id]
    center.remove(form.error_id)
    assert item.remaining == frozen and feed.history[second].remaining == 0.25
    assert feed.queue == [first, second, late]
    form.dismiss()
    pump(lambda: stack.window.get_mapped() and first in stack.cards, "Stack did not resume")
    assert list(stack.cards) == [first, second]
    assert 0 < item.remaining <= frozen
    assert 0 < feed.history[second].remaining <= 0.25
    pump(lambda: second not in feed.history, "Deferred transient did not expire")
    assert item.remaining < frozen and feed.visible == [first, late]
    # A background failure must get priority when the covering dialog closes,
    # even if older previews already fill the stack.
    shell.action("switch")
    error = center.error("Could not change keyboard layout", "Sway rejected the change")
    assert not stack.window.get_visible()
    shell.action("switch")
    pump(lambda: error in stack.cards, "Background error stayed below the fold", timeout=2)
    shell.action("switch")
    shell.action("hide-notifications")
    shell.action("switch")
    pump(lambda: shell.prompt is None and not feed.paused, "Switcher did not close")
    assert not stack.window.get_visible() and not feed.queue
    # With no prior stack, only a new arrival can cause a preview to map.
    shell.action("help")
    fresh = send("While reading shortcuts")
    assert not stack.window.get_visible() and not stack.timer
    shell.action("help")
    pump(lambda: fresh in stack.cards, "Help suppressed the first notification")
    assert feed.visible == [fresh]
    for ident in list(feed.history):
        center.remove(ident)
    print("Preview lifetime across workspace changes, modal handoffs and explicit dismissal passed")


def exercise_notifications() -> None:
    wheel = Wheel()
    event = Gdk.EventScroll()
    event.direction, event.time = Gdk.ScrollDirection.DOWN, 42
    assert wheel.step(event) == 1
    event.direction, event.delta_y = Gdk.ScrollDirection.SMOOTH, 1.5
    assert wheel.step(event) == 0, "Duplicate wheel notch"
    event.time, event.delta_y = 52, -0.5
    assert wheel.step(event) == 0 and wheel.step(event) == -1

    center = shell.notifications
    stack, feed = center.previews, center.feed
    for ident in list(feed.history):
        center.remove(ident)
    pump(lambda: center.bus.connection, "No notification service")

    def send(title: str, *options: str, body: str = "Details") -> int:
        with subprocess.Popen(
            ["notify-send", "-p", "-a", "Builds", *options, title, body], stdout=subprocess.PIPE
        ) as client:
            pump(lambda: client.poll() is not None, "D-Bus notification timed out")
            result = client.communicate()[0]
            assert client.returncode == 0
            return int(result)

    task = shell.current
    with patch.dict(shell.catalogue.appearance, motion=True):
        exercise_preview_lifetime(send)
        first_id = center.push(Notice("Builds", "Checking the workspace", "Details"))
        card = stack.cards[first_id]
        pump(lambda: card.visibility.value > 0, "Card did not animate in")
        assert card.meter.get_visible()
        pump(lambda: card.meter.get_allocated_height() > 1, "Countdown not allocated")
        assert (card.widget.get_allocated_width(), card.widget.get_allocated_height()) == (
            NOTICE.width,
            NOTICE.height,
        )
        assert card.meter.get_allocated_width() == 6
        assert card.meter.get_allocated_height() == NOTICE.height - 14
        assert card.meter.translate_coordinates(card.widget, 0, 0) == (5, 7)
        assert card.meter.get_clip().equal(card.meter.get_allocation())
        assert not card.header.source.get_layout().is_ellipsized()
        overflow = "Long text\n" * 75
        center.push(Notice("Service " * 16, overflow, overflow * 12), first_id)
        pump(lambda: card.detail.get_layout().is_ellipsized(), "Replacement did not settle")
        assert len(card.detail.get_text()) <= 256 and feed.history[first_id].body == overflow * 12
        for line in (card.header.source, card.title, card.detail):
            assert line.get_single_line_mode() and line.get_layout().get_line_count() == 1
            assert line.get_layout().is_ellipsized(), line.get_text()[:20]
        assert not card.header.timestamp.get_layout().is_ellipsized()
        assert (card.widget.get_allocated_width(), card.widget.get_allocated_height()) == (
            NOTICE.width,
            NOTICE.height,
        )
        crossing = Gdk.EventCrossing()
        crossing.detail = Gdk.NotifyType.NONLINEAR
        stack.hover(stack.window, crossing, True)
        assert not stack.timer
        card.item.remaining = card.item.duration / 2
        card.progress()
        assert card.meter.get_fraction() == 0.5
        card.item.remaining = 0.001
        card.progress()
        assert card.meter.get_fraction() == 1 / NOTICE.gauge_steps
        typing = card.typing.tick
        center.push(Notice("Test", "Second", ""))
        center.push(Notice("Test", "Third", ""))
        assert card.typing.tick == typing
        stack.shift(1)
        stack.shift(-1)
        assert stack.cards[first_id] is card
        center.push(Notice("Updates", "Finished", "Details"), first_id)
        assert stack.cards[first_id] is card and card.title.get_text() == "Finished"
        assert card.meter.get_fraction() == 1
        assert not stack.timer, "Updating a hovered stack restarted expiry"
        stack.hover(stack.window, crossing, False)
        assert stack.timer
        pump(lambda: card.visibility.value == 1, "Card never settled")
        for text in (card.header.source, card.header.timestamp):
            check_heading(text)
        stack.hide()
        center.push(Notice("Apps", "Reopened", ""))
        pump(lambda: not stack.retiring and stack.fade.value == 1, "Dismissal left stale cards")
        assert len(stack.canvas.get_children()) == 3
        stack.hide()
        pump(lambda: not stack.window.get_visible(), "Dismissal did not complete")
        for ident in list(feed.history):
            center.remove(ident)
    first = send("One", "-t", "350")
    pump(lambda: not stack.window.get_visible(), "Timer did not hide preview")
    assert first in feed.history and feed.unread.current == 1
    a = send("Two")
    b = send("Three", body="First line\nSecond line\nThird line")
    c = send("Four")
    assert feed.visible == [a, b] and feed.below == 1 and stack.lower.get_visible()
    card = stack.cards[a]
    assert not card.meter.get_visible() and card.title.get_text() == "Two"
    assert card.typing.tick is None and card.visibility.tick is None and stack.fade.tick is None
    stack.lower.clicked()
    assert feed.visible == [b, c] and stack.upper.get_visible()
    assert stack.upper.goal == 1 and stack.lower.goal == 0
    original = stack.cards[c]
    assert send("Updated", "-r", str(c)) == c and len(feed.history) == 4
    assert original is stack.cards[c] and original.title.get_text() == "Updated"
    stack.upper.clicked()
    assert feed.visible == [a, b] and shell.current is task
    keys("-M", "logo", "-k", "Escape", "-m", "logo")
    pump(lambda: not stack.window.get_visible(), "Hide shortcut failed")
    assert not feed.queue and len(feed.history) == 4
    keys("-M", "logo", "-k", "i", "-m", "logo", "-s", "260", "-k", "Down")
    inbox = shell.prompt
    assert isinstance(inbox, Inbox) and inbox.selected == b
    extra = send("While reading")
    assert inbox.selected == b and feed.queue == [extra] and not stack.timer
    chosen = inbox.by_id[b]
    assert chosen.reveal.get_child_revealed()
    # The headline must not cover the selected row's glass or its accent stripe.
    assert background(chosen.get_children()[0], hover=True).alpha < 0.15
    assert chosen.dismiss.get_allocated_width() == chosen.dismiss.get_allocated_height() == 40
    assert chosen.dismiss.get_accessible().get_name() == "Dismiss notification"
    assert not chosen.actions.get_children()
    for n in range(12):
        center.push(Notice("Builds", f"Job {n}", "Details"))
    pump(lambda: inbox.scroll.get_vadjustment().get_value() > 0, "Selection was lost on arrival")
    assert inbox.selected == b
    # The outer list must scroll before the revealer clips the start of the message.
    pane = chosen.detail.get_children()[0]
    assert pane.get_allocated_height() == 3 * 22
    assert chosen.reveal.get_allocated_height() == chosen.detail.get_allocated_height()
    headline = chosen.header.get_parent()
    assert isinstance(headline, Gtk.Box) and isinstance(pane, Gtk.ScrolledWindow)
    subject = headline.get_children()[-1]
    viewport = pane.get_child()
    assert isinstance(viewport, Gtk.Viewport)
    message = viewport.get_child()
    assert isinstance(subject, Gtk.Label) and isinstance(message, Gtk.Label)
    check_leading(subject, message)
    unread = {i for i in inbox.ids if not feed.history[i].read}
    adjustment = inbox.scroll.get_vadjustment()
    adjustment.set_value(0)
    scroll_down(inbox.scroll)
    pump(lambda: adjustment.get_value() > 0, "Wheel did not scroll the inbox")
    assert inbox.selected == b and all(not feed.history[i].read for i in unread)
    before = adjustment.get_value()
    center.push(Notice("Builds", "Another job", "Details"))
    pump(lambda: adjustment.get_value() > before, "New arrival did not preserve the viewport")
    assert adjustment.get_value() < adjustment.get_page_size()
    assert chosen.get_allocation().y >= adjustment.get_value() + adjustment.get_page_size()
    keys("-k", "Tab")
    assert inbox.window.get_focus() == chosen.dismiss
    rect = chosen.get_allocation()
    assert rect.y >= adjustment.get_value() - 1
    assert rect.y + rect.height <= adjustment.get_value() + adjustment.get_page_size() + 1
    previous = inbox.index
    step = inbox.page_size
    keys("-k", "Page_Up")
    assert inbox.index == previous - step
    assert inbox.selected in unread and feed.history[inbox.selected].read
    keys("updated")
    assert inbox.ids == [c]
    check_centered(inbox)
    keys("-k", "Delete")
    assert c not in feed.history and extra in feed.history
    keys("-k", "Escape")
    pump(lambda: shell.prompt is None, "Inbox did not close")
    assert extra in feed.queue and all(not feed.history[i].read for i in feed.queue)
    stack.hide()
    with patch.dict(shell.catalogue.appearance, motion=True):
        plain = center.push(Notice("Chat", "Update", "Welcome"))
        actions = (("default", "Join"), ("later", "Remind me later"), ("decline", "Decline"))
        ident = center.push(Notice("Calendar", "Meeting", "Design", actions=actions))
        center.open(plain)
        dialog = shell.prompt
        assert isinstance(dialog, Inbox)
        pump(lambda: dialog.transition.value == 1, "Inbox did not open")
        row = dialog.by_id[ident]
        assert row.get_style_context().has_class("unread")
        assert "Enter" not in dialog.hints.get_text()
        source_x = row.header.source.get_allocation().x
        assert source_x == dialog.by_id[plain].header.source.get_allocation().x
        dialog.select(0)
        pump(row.reveal.get_child_revealed, "Inline actions did not open")
        assert "Enter" in dialog.hints.get_text()
        assert not row.get_style_context().has_class("unread")
        assert source_x == row.header.source.get_allocation().x
        assert not dialog.by_id[plain].reveal.get_reveal_child()
        buttons = row.actions.get_children()
        assert [b.get_accessible().get_name() for b in buttons] == [name for _, name in actions]
        assert buttons[0].get_accessible().get_description() == "Default action"
        assert buttons[0].get_allocated_width() < buttons[1].get_allocated_width()
        first = buttons[0].translate_coordinates(row, 0, 0)
        last = row.dismiss.translate_coordinates(row, 0, 0)
        assert first and last and first[0] == 14 and first[1] == last[1]
        assert last[0] + row.dismiss.get_allocated_width() == row.get_allocated_width()
        assert row.dismiss.get_allocated_width() == row.dismiss.get_allocated_height() == 40
        square = row.dismiss.get_child()
        assert square and square.translate_coordinates(row.dismiss, 0, 0) == (5, 5)
        assert square.get_allocated_width() == square.get_allocated_height() == 30
        for text in row.header.get_children():
            assert isinstance(text, Gtk.Label)
            check_heading(text)
        baselines = set()
        for control in buttons:
            assert isinstance(control, Gtk.Button)
            assert control.get_allocated_height() == row.dismiss.get_allocated_height()
            caption = control.get_child()
            assert isinstance(caption, Gtk.Label)
            style = caption.get_style_context()
            role = "glassHighlight" if control is buttons[0] else "glassText"
            assert style.get_color(caption.get_state_flags()) == style.lookup_color(role)[1]
            _, y = caption.get_layout_offsets()
            baselines.add(y + caption.get_layout().get_baseline() / 1024)
        assert len(baselines) == 1
        keys("-k", "Tab")
        assert dialog.window.get_focus() == buttons[0]
        keys("-k", "Down")
        assert dialog.selected == plain and dialog.window.get_focus() == dialog.entry
        assert not row.detail.get_sensitive()
        row.dismiss.clicked()
        assert ident in feed.history
        keys("-k", "Tab", "-k", "Return")
        assert plain not in feed.history and shell.prompt is dialog
        dialog.select(0)
        row.dismiss.clicked()
        assert ident not in feed.history and shell.prompt is dialog
        dialog.dismiss()
        pump(lambda: shell.prompt is None, "Inbox did not close after dismissals")
    # Long labels should truncate within the existing frame.
    long_names = tuple((str(i), f"Remind me at another time today ({i})") for i in range(3))
    ident = center.push(Notice("Calendar", "Meeting", "", actions=long_names))
    center.open(ident)
    dialog = shell.prompt
    assert isinstance(dialog, Inbox)
    keys("-k", "Tab")
    row = dialog.by_id[ident]
    assert dialog.body.get_allocated_width() == 720
    last = row.dismiss.translate_coordinates(row, 0, 0)
    assert last and last[0] + row.dismiss.get_allocated_width() == row.get_allocated_width()
    focused = row.actions.get_children()[0]
    assert isinstance(focused, Gtk.Button)
    caption = focused.get_child()
    assert isinstance(caption, Gtk.Label) and caption.get_layout().is_ellipsized()
    assert focused.get_has_tooltip() and focused.get_accessible().get_name() == long_names[0][1]
    assert dialog.window.get_focus() == focused
    other = center.push(Notice("Chat", "Update", ""))
    assert dialog.window.get_focus() == focused
    center.remove(other)

    # Only replacing the focused notification should reset focus to search.
    short = tuple((str(i), f"{i} min") for i in range(1, 6))
    center.push(Notice("Calendar", "Reminders", "", actions=short), replace=ident)
    assert dialog.window.get_focus() == dialog.entry
    row = dialog.by_id[ident]
    pump(lambda: row.actions.get_allocated_width() > 1, "Missing short actions")
    assert row.actions.get_allocated_height() == row.dismiss.get_allocated_height() == 40

    many = tuple((str(i), f"Remind me in {i} minutes") for i in range(1, 7))
    center.push(Notice("Calendar", "Reminders", "", actions=many), replace=ident)
    row = dialog.by_id[ident]
    pump(lambda: row.actions.get_allocated_width() > 1, "Missing action strip")
    buttons = row.actions.get_children()
    assert row.actions.get_allocated_width() > row.get_allocated_width()
    dismiss_at = row.dismiss.translate_coordinates(row, 0, 0)
    assert dismiss_at
    # Cross the entire strip in both directions without moving ×.
    back = ("-M", "shift", "-k", "Tab", "-m", "shift")
    keys(*back)
    assert dialog.window.get_focus() == dialog.close
    keys(*back)
    assert dialog.window.get_focus() == row.dismiss

    def check_action_focus(button: Gtk.Widget) -> None:
        assert dialog.window.get_focus() == button
        pos = button.translate_coordinates(row, 0, 0)
        assert pos and 9 <= pos[0] <= dismiss_at[0] - button.get_allocated_width()
        assert row.dismiss.translate_coordinates(row, 0, 0) == dismiss_at

    # Keep the Sway checks at the edges, without wtype's fixed delays for each action.
    for button in reversed(buttons):
        send_key(dialog.window, Gdk.KEY_ISO_Left_Tab)
        check_action_focus(button)
    keys(*back)
    assert dialog.window.get_focus() == dialog.entry
    for button in buttons:
        send_key(dialog.window, Gdk.KEY_Tab)
        check_action_focus(button)
    with patch.object(center, "invoke") as invoke:
        keys("-k", "Return")
        pump(lambda: shell.prompt is None, "Action did not close the inbox")
        invoke.assert_called_once_with(ident, many[-1][0])
    center.remove(ident)
    with subprocess.Popen(
        ["notify-send", "-A", "default=Open", "-t", "0", "Action"], stdout=subprocess.PIPE
    ) as client:
        try:
            pump(lambda: feed.queue, "Missing app action")
            stack.cards[feed.visible[0]].widget.clicked()
            keys("-s", "250", "-k", "Return")
            pump(lambda: client.poll() is not None, "Action not delivered")
            assert client.communicate()[0].strip() == b"default"
        finally:
            if client.poll() is None:
                client.terminate()
    assert shell.current is task
    print("Notification timers, stacking, replacement, inbox and app actions passed")


def exercise_desktop_events() -> None:
    server = shell.desktop_events
    assert server is not None
    # An occupied path must not prevent session startup or remove unrelated files.
    with patch("atowm.session.events.logging.warning"):
        assert DesktopEvents.start(environment.runtime, {}) is None
    path = event_path(environment.runtime, environment.applications["WAYLAND_DISPLAY"])
    reader = Reader(path)
    # A queued connection keeps the socket readable even when accept fails.
    # Back off, then serve that same reader once resources are available.
    with patch.object(server, "listener", wraps=server.listener) as listener, patch(
        "atowm.session.events.logging.warning"
    ):
        listener.accept.side_effect = OSError("No descriptors")
        reader.connect()
        pump(lambda: listener.accept.called, "Listener did not attempt to accept")
        listener.accept.assert_called_once()
    center = shell.notifications
    quiet = center.feed.quiet
    received = []

    def receive(event: str) -> dict:
        def ready() -> bool:
            received.extend(message for _, message in reader.updates())
            return any(message["event"] == event for message in received)

        pump(ready, f"Missing desktop event {event}")
        index = next(i for i, message in enumerate(received) if message["event"] == event)
        return received.pop(index)

    initial = receive("shell")["state"]
    assert not initial["quiet"] and "notification" not in initial
    assert set(initial["capture"]) == {"screen", "mic", "camera"}
    other = Reader(path)
    other.connect()
    pump(lambda: list(other.updates()), "Second reader was not rejected")
    assert other.connection is None
    # Notifications are deliveries, even when Do Not Disturb suppresses a
    # transient before the next GTK turn. Keep whitespace and the entire body.
    quiet.publish(True)
    body = "First  line\n" + "long " * 100
    hidden = center.push(Notice("Chat", "Hidden", body, transient=True))
    assert hidden not in center.feed.history
    assert receive("quiet")["value"] is True
    assert receive("notification")["value"] == {
        "id": hidden, "source": "Chat", "title": "Hidden", "body": body, "urgent": False,
    }
    quiet.publish(False)
    assert receive("quiet")["value"] is False
    # More arrivals than preview slots, followed by identical replacements
    # before the socket flush. Each delivery must survive in order.
    ids = [center.push(Notice("Build", str(i), "queued")) for i in range(3)]
    for _ in range(2):
        center.push(Notice("Build", "Done", "finished"), ids[-1])
    arrivals = [receive("notification")["value"] for _ in range(5)]
    assert [event["id"] for event in arrivals] == [*ids, ids[-1], ids[-1]]
    assert [event["title"] for event in arrivals] == ["0", "1", "2", "Done", "Done"]
    center.previews.shift(1)
    center.remove(ids[0])
    modal = Gtk.Window()
    center.previews.cover(modal)
    extra = center.push(Notice("Chat", "Behind modal", "message"))
    modal.destroy()
    assert receive("notification")["value"]["id"] == extra
    # A blocked reader disconnects. Reconnecting never replays inbox content.
    with patch.object(server, "send", side_effect=BlockingIOError):
        missed = center.push(Notice("Build", "Offline", "missed"))
        pump(lambda: server.client is None, "Reader backpressure stalled the session")
    reader.close()
    reader = Reader(path)
    reader.connect()
    assert "notification" not in receive("shell")["state"]
    fresh = center.push(Notice("Build", "Online", "new"))
    assert receive("notification")["value"]["id"] == fresh
    # Serialization runs after notification handling, outside the feed listener.
    with patch("atowm.session.events.json.dumps", side_effect=ValueError), patch(
        "atowm.session.events.logging.exception"
    ):
        failed = center.push(Notice("Build", "Error", "encoding"))
        assert server.client and center.previews.timer
        pump(lambda: server.client is None, "Encoder failure leaked the subscription")
    reader.close()
    for ident in [*ids[1:], extra, missed, fresh, failed]:
        center.remove(ident)
    reader = Reader(path)
    reader.connect()
    assert "notification" not in receive("shell")["state"]
    reader.close()
    pump(lambda: server.client is None, "Subscription was not retired")
    print("Desktop events, ordered notification deliveries, backpressure and reconnects passed")


environment = Environment.read()
sway.use(environment.compositor)
load_theme()
exercise_sidebar_options()
catalogue = Catalogue(environment.state)
catalogue.tasks.append(Task(uid(), "Saved", str(Path.home()), str(Path.home()), ["kitty"]))
catalogue.save()
with (
    patch.object(Catalogue, "save", side_effect=OSError("Disk full")),
    patch("atowm.notifications.center.Notifications.error") as report,
):
    assert integrations.load([]) == {}
    shell = Shell(
        environment.runtime,
        replace(environment, login_animation=True),
        Settings(
            presets={"Terminal": {"local": [{"localCommand": ["kitty", "bash", "--norc"]}]}},
            default_presets={"local": "Terminal"},
            status_items=("waterfall", "waterfall"),
            sidebar=rail.Options(maxDockedRows=2),
            clipboard=ClipboardPolicy(enable=True),
            keys=Keybindings(json.loads(os.environ["TEST_KEYS"])),
        ),
    )
    report.assert_called_once_with("Could not save Home workspace", "Disk full")
try:
    assert shell.current.is_home and shell.current not in Catalogue(environment.state).tasks
    shell.catalogue.save()
    assert shell.current in Catalogue(environment.state).tasks
    surfaces = [shell.window, *(bar.window for bar in shell.bars.views.values())]
    pump(lambda: all(w.get_opacity() == 1 for w in surfaces), "login fade did not complete")
    exercise_desktop_events()
    exercise_clipboard()
    exercise_session_menu()
    exercise_network()
    exercise_glyphs()
    exercise_topbar()
    exercise_radio_signals()
    with patch.object(shell.system.monitor, "notify"):
        exercise_controls()
        exercise_targets()
    exercise_status_icons()
    exercise_subscription()
    with input_devices():
        exercise_home()
    with input_devices():
        exercise_cooperative_close()
    # wtype connects a new keyboard for each call. Without another one, clients
    # lose the only keyboard in between and miss the next keys.
    with input_devices():
        exercise_sections()
        exercise()
        exercise_help()
        exercise_keyboard()
        exercise_displays()
        with patch.dict(shell.catalogue.appearance, motion=True):
            exercise_pickers()
        exercise_notifications()
        with patch.dict(shell.catalogue.appearance, motion=False):
            exercise_live_batches()
        exercise_app_cache()
        with patch.dict(shell.catalogue.appearance, motion=True):
            exercise_remote()
            exercise_recovery()
        exercise_presets()
finally:
    provider = shell.items["waterfall"]
    with patch.object(provider, "stop", wraps=provider.stop) as stop:
        shell.shutdown()
        stop.assert_called_once_with()
