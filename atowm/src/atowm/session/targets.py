"""Discover and focus pane and tab targets in the current Sway tree."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import TYPE_CHECKING

from atowm.model import App
from atowm.session import sway

if TYPE_CHECKING:
    from atowm.session.shell import Shell


@dataclass(frozen=True)
class Pane:
    window: int
    app_id: str
    left: int
    top: int
    right: int
    bottom: int
    tile: str | None = None
    selected: bool = False


@dataclass(frozen=True)
class Tab:
    ident: int | str
    title: str
    selected: bool
    anchor: tuple[int, int] | None
    tile: str | None = None


def tabs(ui: Shell, tree: sway.Node) -> list[Tab]:
    path = sway.focus_path(tree)
    output = next((n["rect"] for n in path if n["type"] == "output"), None)
    if not output:
        return []
    focused = path[-1]
    panel = ui.agents.get(ui.current.id)
    result = []
    if panel and focused.get("pid") == os.getpid():
        tile = ui.views[panel.current.id].tab_group()
        if tile:
            content = focused.get("window_rect", {})
            left = focused["rect"]["x"] - output["x"] + content.get("x", 0)
            top = focused["rect"]["y"] - output["y"] + content.get("y", 0)
            for i, app in enumerate(tile.tabs):
                anchor = None
                if controls := panel.tab_buttons.get(app.id):
                    strip, button = controls
                    x = button.get_allocated_width()
                    pos = button.translate_coordinates(strip, x, 0)
                    if pos and 48 <= pos[0] <= strip.get_allocated_width():
                        bottom = button.translate_coordinates(
                            panel.window, x, button.get_allocated_height()
                        )
                        if bottom:
                            anchor = left + bottom[0], top + bottom[1]
                result.append(Tab(app.id, app.label, i == tile.selected, anchor, tile.id))
            return result
    group = sway.tab_group(tree)
    if not group:
        return []
    parent, active = group
    for child in parent["nodes"]:
        deco = child["deco_rect"]
        anchor = None
        if deco["width"] >= 48 and deco["height"] >= 20:
            x = parent["rect"]["x"] - output["x"] + deco["x"] + deco["width"]
            y = parent["rect"]["y"] - output["y"] + deco["y"] + deco["height"]
            anchor = x, y
        result.append(Tab(child["id"], child.get("name") or "Split", child is active, anchor))
    return result


def select_tab(ui: Shell, tree: sway.Node, target: Tab) -> None:
    # Resolve identity again. A tab can close or move while its label is up.
    if target.tile:
        tile = ui.views[ui.current.id].tab_group()
        if tile and tile.id == target.tile:
            for i, tab in enumerate(tile.tabs):
                if tab.id == target.ident:
                    ui.agents[ui.current.id].select(tile, i)
                    return
    elif group := sway.tab_group(tree):
        for child in group[0]["nodes"]:
            if child["id"] == target.ident:
                sway.focus_tab(child)
                return


def panes(ui: Shell, tree: sway.Node) -> list[Pane]:
    ancestry = sway.focus_path(tree)
    output = next((n for n in ancestry if n["type"] == "output"), None)
    desktop = next((n for n in ancestry if n["type"] == "workspace"), None)
    if not output or not desktop:
        return []
    return window_panes(ui, desktop, output["rect"], ancestry[-1])


def window_panes(
    ui: Shell, desktop: sway.Node, bounds: dict[str, int], focused: sway.Node
) -> list[Pane]:
    """Visible application rectangles relative to their output, including nested tiles."""
    result = []
    panel = ui.agents.get(desktop["name"].removeprefix("atowm-"))
    for node in sway.windows(desktop):
        if not node.get("visible"):
            continue
        rect = node["rect"]
        x, y = (rect[k] - bounds[k] for k in ("x", "y"))
        if panel and node.get("pid") == os.getpid():
            content = node.get("window_rect", {})
            children = []
            for tile in ui.views[panel.current.id].visible.tiles():
                app = tile.current
                if not isinstance(app, App) or not (screen := panel.screens.get(app.id)):
                    continue
                if not screen.get_mapped():
                    continue
                origin = screen.translate_coordinates(panel.window, 0, 0)
                if origin:
                    left = x + content.get("x", 0) + origin[0]
                    top = y + content.get("y", 0) + origin[1]
                    children.append(
                        Pane(
                            node["id"],
                            app.label,
                            left,
                            top,
                            left + screen.get_allocated_width(),
                            top + screen.get_allocated_height(),
                            tile.id,
                            node is focused and tile is ui.views[panel.current.id].focus,
                        )
                    )
            if children:
                result.extend(children)
                continue
        border = node.get("current_border_width", 0)
        result.append(
            Pane(
                node["id"],
                node.get("app_id") or "",
                x + border,
                y + border,
                x + rect["width"] - border,
                y + rect["height"] - border,
                selected=node is focused,
            )
        )
    return result
