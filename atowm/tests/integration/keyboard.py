"""Switch layouts through the GTK shell and inspect the virtual keyboards in Sway."""

import json
import os
from unittest.mock import patch

from atowm.environment import Environment
from atowm.keybindings import Keybindings
from atowm.notifications.feed import Notice
from atowm.reading import Absent
from atowm.session import sway
from atowm.session.shell import Shell
from atowm.settings import Settings
from atowm.status.keyboard import KeyboardPicker
from atowm.theme import load_theme
from atowm.ui.bindings import Gtk, Layer
from desktop import check_dividers, input_devices, keys, pump


def groups() -> list[int]:
    return [
        board["xkb_active_layout_index"]
        for board in sway.query("get_inputs")
        if len(board.get("xkb_layout_names", [])) > 1
    ]


def open_picker(shell: Shell) -> KeyboardPicker:
    keys("-M", "logo", "-M", "ctrl", "-k", "space", "-m", "ctrl", "-m", "logo")
    pump(lambda: isinstance(shell.prompt, KeyboardPicker), "Keyboard shortcut did not open")
    assert isinstance(shell.prompt, KeyboardPicker)
    return shell.prompt


def exercise(shell: Shell) -> None:
    ((monitor, bar),) = shell.bars.views.items()
    button = bar.keyboard
    assert button is not None
    device = shell.system.keyboard
    pump(lambda: isinstance(device.current, Absent), "Expected no layouts on the empty seat")
    assert not button.get_visible()
    with patch.object(device, "read", wraps=device.read) as read:
        shell.action("keyboard")
        panel = shell.prompt
        assert isinstance(panel, KeyboardPicker) and not panel.ticks
        read.assert_not_called()
        assert not device.running and device.refresh not in shell.system.pending

    with input_devices("us,gb,de"):
        # Virtual keyboards emit a layout event but no added event. The open
        # picker and the bar must both pick it up from the session subscription.
        sway.command("input type:keyboard xkb_switch_layout 1")
        pump(lambda: button.get_mapped() and button.get_label() == "GB", "Missed layout change")
        check_dividers(bar)
        assert panel.ticks[1].get_opacity() == button.ticks[1].get_opacity() == 1
        keys("-k", "Down", "-k", "Escape")
        pump(lambda: shell.prompt is None, "Escape did not cancel keyboard selection")
        assert groups() == [1]

        point = button.translate_coordinates(bar.window, 10, 10)
        assert point is not None
        sway.command(f"seat seat0 cursor set {point[0]} {point[1]}")
        pump(lambda: button.get_state_flags() & Gtk.StateFlags.PRELIGHT, "No keyboard hover")
        pump(lambda: not device.running and device.refresh not in shell.system.pending, "Read pending")
        with patch.object(device, "read", wraps=device.read) as read:
            sway.command("seat seat0 cursor press button1")
            sway.command("seat seat0 cursor release button1")
            pump(button.menu.get_mapped, "Keyboard menu did not open")
            read.assert_not_called()
            assert not device.running and device.refresh not in shell.system.pending
        button.menu.activate_item(button.menu.get_children()[2], True)
        pump(lambda: button.get_label() == "DE" and not device.writing, "Menu did not switch")
        assert groups() == [2]

        picker = open_picker(shell)
        assert Layer.get_monitor(picker.window) == monitor
        keys("-k", "Down")
        # The checkmark follows Sway while the user's highlight stays on US.
        sway.command("input type:keyboard xkb_switch_layout 1")
        pump(lambda: picker.ticks[1].get_opacity() == 1, "Missed external layout change")
        keys("-k", "Return")
        pump(lambda: shell.prompt is None and not device.writing, "Layout change did not finish")
        assert groups() == [0] and button.get_label() == "US"

        # Choose US again before GTK processes the external switch to GB.
        sway.command("input type:keyboard xkb_switch_layout 1")
        button.menu.get_children()[0].activate()
        pump(lambda: not device.writing, "Cached layout was not verified")
        assert groups() == [0]

        # Attach an incompatible keyboard before GTK can see the changed seat.
        # A failed switch must leave both keyboards untouched and surface the
        # error even when older notifications fill the stack.
        center = shell.notifications
        stack = center.previews
        for _ in range(center.feed.capacity):
            center.push(Notice("Test", "Earlier", ""))
        conflict = open_picker(shell)
        with input_devices("us,de,gb"):
            row = conflict.rows.get_row_at_index(1)
            assert row is not None
            row.activate()
            pump(
                lambda: shell.prompt is None
                and stack.window.get_mapped()
                and any("different layout lists" in card.item.body for card in stack.cards.values()),
                "Layout failure hidden behind earlier notifications",
                timeout=2,
            )
            assert groups() == [0, 0]
            pump(lambda: not button.get_visible(), "Incompatible keyboards still selectable")
        pump(lambda: button.get_visible() and button.get_label() == "US", "Missing layout after recovery")
    pump(lambda: not button.get_visible(), "Stale layout after unplug")
    check_dividers(bar)
    print("Keyboard menu, shortcut, external changes, incompatible layouts and recovery passed")


load_theme()
environment = Environment.read()
sway.use(environment.compositor)
keybindings = Keybindings(json.loads(os.environ["TEST_KEYS"]))
shell = Shell(environment.runtime, environment, Settings(keys=keybindings))
try:
    exercise(shell)
finally:
    shell.shutdown()
