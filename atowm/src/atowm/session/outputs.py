"""Place layer surfaces in Sway's logical desktop coordinates."""

from __future__ import annotations

from atowm.session import sway
from atowm.ui.bindings import Gdk, Gtk, Layer


def monitors(display: Gdk.Display) -> set[Gdk.Monitor]:
    return {m for i in range(display.get_n_monitors()) if (m := display.get_monitor(i)) is not None}


def connector(screen: Gdk.Screen, monitor: Gdk.Monitor | None) -> str | None:
    """Read the Wayland output name, independent of position, scaling and model."""
    if monitor is not None:
        display = screen.get_display()
        for index in range(display.get_n_monitors()):
            if display.get_monitor(index) == monitor:
                # GTK 3 exposes the xdg-output name only through this screen API.
                return screen.get_monitor_plug_name(index)
    return None


def leftmost(display: Gdk.Display) -> Gdk.Monitor | None:
    return min(
        monitors(display),
        key=lambda m: (m.get_geometry().x, m.get_geometry().y),
        default=None,
    )


def for_workspace(display: Gdk.Display, workspace: sway.Node) -> Gdk.Monitor | None:
    # Mouse position is independent of keyboard focus. Sway includes the reserved
    # edges in output coordinates but excludes them from the workspace rectangle.
    rect = workspace["rect"]
    return display.get_monitor_at_point(rect["x"] + rect["width"] // 2, rect["y"] + rect["height"] // 2)


def focused(display: Gdk.Display, workspaces: list[sway.Node]) -> Gdk.Monitor | None:
    for workspace in workspaces:
        if workspace["focused"]:
            return for_workspace(display, workspace)
    return leftmost(display)


def place(window: Gtk.Window, monitor: Gdk.Monitor | None) -> None:
    if monitor is not None and Layer.get_monitor(window) != monitor:
        Layer.set_monitor(window, monitor)
