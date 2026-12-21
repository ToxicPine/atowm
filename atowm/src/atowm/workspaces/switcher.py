"""Search live workspaces from the display with keyboard focus."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from atowm.model import Task
from atowm.ui.picker import Picker
from atowm.ui.widgets import label
from atowm.workspaces.activity import WorkspaceRow

if TYPE_CHECKING:
    from atowm.session.shell import Shell


class Switcher(Picker[Task]):
    batch_size = 12

    def __init__(self, ui: Shell) -> None:
        super().__init__(
            ui, "Switch workspace", "atowm-switch", "Search workspaces and projects…", "Switch"
        )
        self.targets = self.ui.workspaces(visible_first=True)
        self.rendered: dict[int, tuple[Task, str | None, bool]] = {}
        self.rows.set_activate_on_single_click(True)
        self.present()

    def refresh(self) -> None:
        if self.closing:
            return
        previous = self.matches[self.index] if self.matches else None
        self.targets = self.ui.workspaces(visible_first=True)
        # Branch and device labels subscribe directly. Other row content
        # depends on mutable task fields, output placement and current focus.
        self.rendered = {
            id(task): old
            for task in self.targets
            if (old := self.rendered.get(id(task))) is not None
            and old == (task, self.ui.output(task), task is self.ui.current)
        }
        self.rows.prune(set(self.rendered))
        self.filter(previous=previous)

    def filter(self, *_: object, previous: Task | None = None) -> None:
        words = self.entry.get_text().casefold().split()
        if not words:
            previous = previous or self.ui.current
            selected = next((i for i, task in enumerate(self.targets) if task is previous), 0)
            self.replace(self.targets, "No matching workspaces", selected)
            return
        matches: list[Task] = []
        selected = 0
        for task in self.targets:
            text = [task.title, task.section, Path(task.project).name, task.attention, task.outcome]
            if remote := task.remote:
                text.extend((task.project, remote.path, self.ui.ssh.name(remote)))
            else:
                text.append(self.ui.activity.worktrees.branch(task.cwd))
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
        output = self.ui.output(task)
        current = task is self.ui.current
        self.rendered[id(task)] = replace(task), output, current
        if output:
            here = label("Current" if current else output, "combo", 14)
            self.ui.monitors.apply(here, output)
            here.set_tooltip_text(output)
            row.headline.add(here)
        return row

    def accept(self) -> None:
        if self.matches:
            task = self.matches[self.index]
            self.dismiss(after=lambda: self.ui.open(task))
