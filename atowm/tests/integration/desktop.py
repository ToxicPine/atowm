"""Shared GTK and headless Sway fixtures for desktop scenarios."""

import os
import subprocess
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from atowm.status.capture import Source
from atowm.status.topbar import TopBar
from atowm.ui.bindings import Gtk


def pump(until: Callable[[], object], message: str, *, timeout: float = 10) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        if until():
            return
        time.sleep(0.01)
    raise RuntimeError(message)


def keys(*args: str) -> None:
    with subprocess.Popen(["wtype", "-s", "100", *args, "-s", "50"]) as keyboard:
        pump(lambda: keyboard.poll() is not None, "Keyboard input timed out")
        assert keyboard.wait() == 0


@contextmanager
def input_devices(layouts: str = "us") -> Iterator[Callable[[int, int], None]]:
    """Yield a function that drags from the cursor with the left button."""
    # Headless wlroots has no input devices. Attach a test keyboard and pointer.
    env = {**os.environ, "XKB_DEFAULT_LAYOUT": layouts}
    with subprocess.Popen(
        ["test-devices"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env
    ) as devices:
        try:
            assert devices.stdout and devices.stdout.readline().strip() == "ready"
            pipe, replies = devices.stdin, devices.stdout
            assert pipe

            def drag(dx: int, dy: int) -> None:
                # Press, clear the drag threshold, cross over and release.
                for line in ("0 0 1", "40 40 1", f"{dx - 40} {dy - 40} 1", "1 1 1", "0 0 0"):
                    print(line, file=pipe, flush=True)
                    assert replies.readline().strip() == "done"

            yield drag
        finally:
            devices.terminate()


def check_dividers(bar: TopBar) -> None:
    row = bar.window.get_child()
    assert isinstance(row, Gtk.Box)
    links, *right = row.get_children()
    assert isinstance(links, Gtk.Box)
    network, divider, server = links.get_children()
    assert network == bar.network and server == bar.server
    assert isinstance(divider, Gtk.Separator)
    assert divider.get_visible() == (network.get_visible() and server.get_visible())
    indicators = bar.lamps[Source.SCREEN].get_parent()
    expected = [*bar.items.values(), bar.inbox, bar.controls, indicators]
    expected.extend(item for item in (bar.keyboard, bar.battery, bar.clock) if item is not None)
    assert right[::2] == expected
    assert len(right) == 2 * len(expected) - 1
    visible = [child for child in right if child.get_visible()]
    assert visible[::2] == [section for section in right[::2] if section.get_visible()]
    assert len(visible) % 2 == 1
    for divider in right[1::2]:
        assert isinstance(divider, Gtk.Separator)
        assert divider.get_orientation() == Gtk.Orientation.VERTICAL
        margin = divider.get_style_context().get_margin(divider.get_state_flags())
        assert margin.left == margin.right > 0
