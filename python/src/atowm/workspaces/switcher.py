"""Search live workspaces from the display with keyboard focus."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from atowm.model import SECTIONS
from atowm.session import sway
from atowm.session.targets import Workspace, workspaces
from atowm.ui.widgets import label
from atowm.workspaces.activity import WorkspaceRow
from atowm.workspaces.picker import WorkspacePicker

if TYPE_CHECKING:
    from atowm.session.shell import Shell


class Switcher(WorkspacePicker[Workspace]):
    def __init__(self, ui: Shell) -> None:
        super().__init__(
            ui, "Switch workspace", "atowm-switch", "Search workspaces and projects…", "Switch"
        )
        self.targets = self.ordered_targets()
        self.rows.set_activate_on_single_click(True)
        self.present()

    def ordered_targets(self) -> list[Workspace]:
        # Mirror the rail's visible rows first in each section. The numbered
        # guide keeps its stable keyboard order even as focus moves.
        def order(target: Workspace) -> tuple[int, int]:
            if target.task:
                return SECTIONS.index(target.group), 0 if target.output else 2
            if target.output and target.title == "Home":
                return SECTIONS.index("Active"), 1
            return len(SECTIONS), 0

        return sorted(workspaces(self.ui, sway.query("get_tree")), key=order)

    def refresh(self) -> None:
        if self.closing:
            return
        previous = self.matches[self.index] if self.matches else None
        self.targets = self.ordered_targets()
        self.filter(previous=previous)
        self.anchor_search()

    def filter(self, *_: object, previous: Workspace | None = None) -> None:
        words = self.entry.get_text().casefold().split()
        matches: list[Workspace] = []
        selected = 0
        for target in self.targets:
            text = [target.title, target.group, target.detail]
            if task := target.task:
                text.extend((Path(task.project).name, task.attention, task.outcome))
                text.append(self.ui.activity.worktrees.branches.get(task.cwd, ""))
                if task.working:
                    text.append("working")
                if task.attention:
                    text.append("input")
                if task.outcome == "complete":
                    text.append("done")
            haystack = " ".join(text).casefold()
            if not all(word in haystack for word in words):
                continue
            if previous is not None:
                chosen = target.task is previous.task and target.window == previous.window
            else:
                chosen = not words and target.selected
            if chosen:
                selected = len(matches)
            matches.append(target)
        empty = "No matching workspaces" if self.targets else "No workspaces yet   ·   Super+N"
        self.replace(matches, empty, selected)

    def content(self, target: Workspace) -> WorkspaceRow:
        row = target.content(self.ui)
        if target.output:
            here = label("Current" if target.selected else target.output, "combo", 14)
            self.ui.monitors.apply(here, target.output)
            here.set_tooltip_text(target.output)
            row.metadata.add(here)
        if target.group != "Working":
            row.tag(target.group)
        return row

    def accept(self) -> None:
        if self.matches:
            target = self.matches[self.index]
            self.dismiss(after=lambda: target.focus(self.ui))
