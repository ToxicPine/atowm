"""Exercise a second, non-default keymap through the real compositor and GTK session."""

import json
import os
import subprocess
import time
from collections.abc import Iterator

from atowm.environment import Environment
from atowm.keybindings import Keybindings
from atowm.session import sway
from atowm.session.launcher import Launcher
from atowm.session.menu import SessionMenu
from atowm.session.shell import Shell
from atowm.settings import Settings
from atowm.theme import load_theme
from atowm.ui.bindings import Gtk
from atowm.ui.shortcuts import reference


def labels(widget: Gtk.Widget) -> Iterator[str]:
    if isinstance(widget, Gtk.Label):
        yield widget.get_text()
    elif isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            yield from labels(child)


def press(key: str, modifier: str = "logo", *, shift: bool = False) -> None:
    stroke = ["-k", key]
    if shift:
        stroke = ["-M", "shift", *stroke, "-m", "shift"]
    with subprocess.Popen(
        ["wtype", "-s", "100", "-M", modifier, *stroke, "-m", modifier, "-s", "300"]
    ) as keyboard:
        while keyboard.poll() is None:
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            time.sleep(0.005)
        assert keyboard.wait() == 0


load_theme()
keys = Keybindings(json.loads(os.environ["TEST_KEYS"]))
environment = Environment.read()
sway.use(environment.compositor)
shell = Shell(environment.runtime, environment, Settings(keys=keys))
try:
    press("d")
    press("r")
    assert not shell.prompt, "The old launcher or disabled history shortcut survived"
    press("F2", "alt")
    assert isinstance(shell.prompt, Launcher)
    press("y")
    assert not shell.prompt, "The second launcher binding did not toggle the same action"
    press("b")
    assert not shell.rail.body.get_mapped()
    press("u")
    assert shell.rail.body.get_mapped()
    legend = set(labels(shell.rail.body))
    assert {"Alt+F2", "Super+Enter", "Super+/"} <= legend
    assert not {"Super+D", "Super+Y", "Workspace", "Super+N"} & legend
    assert shell.rail.handle and shell.rail.handle.get_tooltip_text() == "Collapse sidebar  ·  Super+U"
    bar = next(iter(shell.bars.views.values()))
    assert "Alt+F3" in (bar.controls.get_tooltip_text() or "")
    assert "Super+I" not in (bar.inbox.get_tooltip_text() or "")
    press("e", shift=True)
    assert not shell.prompt
    press("p", shift=True)
    assert isinstance(shell.prompt, SessionMenu)
    press("p", shift=True)
    assert not shell.prompt
    press("slash")
    assert shell.help
    shown = set(labels(shell.help.scroll))
    assert {"Power & session", "Super+Shift+P"} <= shown and "Super+Shift+E" not in shown
    assert {"Alt+F2 or Super+Y", "Alt+F3", "Super+U"} <= shown
    assert "Take Action" not in shown
    assert not {"Super+D", "Super+B", "Super+N", "Super+R", "Workspace history", "Hold Super"} & shown
    # Every displayed global shortcut comes from this session's resolved choices.
    rows = [row for column in reference(keys) for _, group in column for row in group]
    assert ("Super+1–9", "Select by number") in rows
    assert ("Super+Shift+Arrows", "Move window") in rows
    assert ("Super+Ctrl+Arrows", "Resize window") in rows
    print("Overrides, aliases, disabled actions, keyboard reference, sidebar and tooltips passed")
finally:
    shell.shutdown()
