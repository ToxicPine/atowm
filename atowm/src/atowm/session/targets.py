"""Discover and focus pane and tab targets in the current Sway tree."""

from __future__ import annotations

from dataclasses import dataclass

from atowm.session import sway


@dataclass(frozen=True)
class Pane:
    window: int
    app_id: str
    left: int
    top: int
    right: int
    bottom: int
    selected: bool = False
    floating_frame: tuple[int, int, int, int] | None = None
    pid: int | None = None


@dataclass(frozen=True)
class Tab:
    ident: int
    title: str
    selected: bool
    anchor: tuple[int, int] | None


def tabs(tree: sway.Node) -> list[Tab]:
    path = sway.focus_path(tree)
    output = next((n["rect"] for n in path if n["type"] == "output"), None)
    if not output:
        return []
    result = []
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


def select_tab(tree: sway.Node, target: Tab) -> None:
    # Resolve identity again. A tab can close or move while its label is up.
    if group := sway.tab_group(tree):
        for child in group[0]["nodes"]:
            if child["id"] == target.ident:
                sway.focus_tab(child)
                return


def panes(tree: sway.Node) -> list[Pane]:
    ancestry = sway.focus_path(tree)
    output = next((n for n in ancestry if n["type"] == "output"), None)
    desktop = next((n for n in ancestry if n["type"] == "workspace"), None)
    if not output or not desktop:
        return []
    return window_panes(desktop, output["rect"], ancestry[-1])


def window_panes(desktop: sway.Node, bounds: dict[str, int], focused: sway.Node) -> list[Pane]:
    """Visible application rectangles relative to their output."""
    result = []
    for node in sway.windows(desktop):
        if not node.get("visible"):
            continue
        # Sway's client offsets account for title bars and hidden borders.
        rect, client = node["rect"], node["window_rect"]
        x, y = (rect[k] - bounds[k] for k in ("x", "y"))
        frame = None
        if node["type"] == "floating_con":
            title = node["deco_rect"]["height"]
            frame = x, y - title, rect["width"], rect["height"] + title
        x += client["x"]
        y += client["y"]
        result.append(
            Pane(
                node["id"],
                node.get("app_id") or "",
                x,
                y,
                x + client["width"],
                y + client["height"],
                selected=node is focused,
                floating_frame=frame,
                pid=node.get("pid"),
            )
        )
    return result
