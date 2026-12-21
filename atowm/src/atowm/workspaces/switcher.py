"""Search live workspaces from the display with keyboard focus."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from atowm.model import Task
from atowm.ui.picker import Picker
from atowm.ui.widgets import label
from atowm.workspaces.activity import WorkspaceRow

if TYPE_CHECKING:
    from atowm.session.shell import Shell


class Switcher(Picker[Task]):
    def __init__(self, ui: Shell) -> None:
        super().__init__(
            ui, "Switch workspace", "atowm-switch", "Search workspaces and projects…", "Switch"
        )
        self.targets = self.ui.workspaces(visible_first=True)
        self.rows.set_activate_on_single_click(True)
        self.present()

    def refresh(self) -> None:
        if self.closing:
            return
        previous = self.matches[self.index] if self.matches else None
        self.targets = self.ui.workspaces(visible_first=True)
        self.filter(previous=previous)

    def filter(self, *_: object, previous: Task | None = None) -> None:
        words = self.entry.get_text().casefold().split()
        matches: list[Task] = []
        selected = 0
        if previous is None and not words:
            previous = self.ui.current
        for task in self.targets:
            text = [task.title, task.section, Path(task.project).name, task.attention, task.outcome]
            if remote := task.remote:
                text.extend((task.project, remote.path, self.ui.ssh.name(remote)))
            else:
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
            if task is previous:
                selected = len(matches)
            matches.append(task)
        self.replace(matches, "No matching workspaces", selected)

    def content(self, task: Task) -> WorkspaceRow:
        row = self.ui.activity.content(task)
        row.metadata.add(label(task.section.upper(), "group"))
        if output := self.ui.output(task):
            here = label("Current" if task is self.ui.current else output, "combo", 14)
            self.ui.monitors.apply(here, output)
            here.set_tooltip_text(output)
            row.headline.add(here)
        return row

    def accept(self) -> None:
        if self.matches:
            task = self.matches[self.index]
            self.dismiss(after=lambda: self.ui.open(task))
