"""Shared task rows for the persistent rail and the numbered workspace selector."""

from __future__ import annotations

import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from math import ceil
from pathlib import Path

from atowm.model import Launch, Task
from atowm.reading import Reading, Unavailable
from atowm.ui import glyphs
from atowm.ui.bindings import GLib, Gtk, Pango
from atowm.ui.widgets import TextLines, box, label
from atowm.workspaces.worktrees import Worktrees

STATUS_NAMES = {
    "attention": "Needs input",
    "running": "Working",
    "complete": "Done",
    "stopped": "Stopped",
    "failed": "Failed",
}


class StatusIcon(glyphs.Icon):
    def __init__(self, kind: str) -> None:
        super().__init__(glyphs.WORK[kind])
        self.kind = kind
        self.get_style_context().add_class(kind)
        self.get_accessible().set_name(STATUS_NAMES[kind])


class Branch(Gtk.Box):
    def __init__(self, cwd: str) -> None:
        super().__init__(spacing=5)
        self.cwd = cwd
        self.set_no_show_all(True)
        icon = glyphs.Icon(glyphs.BRANCH)
        icon.get_style_context().add_class("branch")
        icon.set_size_request(12, 14)
        self.add(icon)
        self.name = label("", "branch", 32)
        self.name.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self.pack_start(self.name, True, True, 0)
        icon.show()
        self.name.show()

    def display(self, branch: str) -> None:
        self.name.set_text(branch)
        self.name.set_tooltip_text(f"Worktree · {branch}\n{self.cwd}")
        self.show()

    def update(self, reading: Reading[str]) -> None:
        if isinstance(reading, Unavailable):
            self.hide()
        else:
            self.display(reading.value)


class WorkspaceRow(TextLines):
    """Project and status share a baseline. Only extra details extend the row."""

    def __init__(self, project: str, title: str) -> None:
        super().__init__("workspaceRow")
        self.metadata = box(spacing=8)
        self.project = label((Path(project).name or "/") if project else "~", "project", 32)
        self.project.set_tooltip_text(project or str(Path.home()))
        self.metadata.pack_start(self.project, True, True, 0)
        self.add(self.metadata)
        self.headline = box(spacing=10)
        self.title = label(title, "taskTitle", 42)
        self.headline.pack_start(self.title, True, True, 0)
        self.add(self.headline)

    @classmethod
    def saved(cls, entry: Launch, timestamp: str) -> WorkspaceRow:
        row = cls(entry.project, entry.title)
        row.metadata.add(label(timestamp, "savedTime"))
        if entry.branch:
            branch = Branch(entry.cwd)
            branch.display(entry.branch)
            row.add(branch)
        return row


class Activity:
    def __init__(self, pool: ThreadPoolExecutor, changed: Callable[[], None]) -> None:
        self.worktrees = Worktrees(pool, changed)
        self.clocks: dict[Gtk.Label, Task] = {}
        self.timer: int | None = None
        self.deadline = 0.0

    def update_clock(self, clock: Gtk.Label, task: Task, now: float) -> float | None:
        text, deadline = task.elapsed_at(now)
        if clock.get_text() != text:
            clock.set_text(text)
        return deadline

    def schedule(self, deadline: float | None) -> None:
        if deadline is None:
            return
        # Coalesce staggered starts into at most one wakeup per second.
        now = time.monotonic()
        deadline = max(now + 1, deadline)
        if self.timer is not None and self.deadline <= deadline:
            return
        self.cancel_timer()
        self.deadline = deadline
        delay = ceil(1000 * (deadline - now))
        self.timer = GLib.timeout_add(delay, self.tick)

    def tick(self) -> bool:
        self.timer = None
        now = time.monotonic()
        deadlines = (self.update_clock(w, task, now) for w, task in self.clocks.items())
        self.schedule(min((t for t in deadlines if t is not None), default=None))
        return GLib.SOURCE_REMOVE

    def cancel_timer(self) -> None:
        if self.timer is not None:
            GLib.source_remove(self.timer)
            self.timer = None

    def stop(self) -> None:
        self.cancel_timer()
        self.worktrees.stop()

    def status(self, task: Task, *, show_time: bool = True) -> Gtk.Box:
        state = box(spacing=2)
        if task.attention:
            kind = "attention"
        elif task.working:
            kind = "running"
        elif task.outcome:
            kind = task.outcome
        else:
            return state
        icon = StatusIcon(kind)
        state.set_tooltip_text(task.attention or STATUS_NAMES[kind])
        state.add(icon)
        if kind == "running" and show_time:
            state.get_style_context().add_class("timed")
            clock = label(task.elapsed, "elapsed")
            clock.set_xalign(0.5)
            state.pack_start(clock, True, False, 0)
            clock.connect("map", lambda w: self.add_clock(w, task))
            clock.connect("unmap", self.remove_clock)
        return state

    def add_clock(self, clock: Gtk.Label, task: Task) -> None:
        self.clocks[clock] = task
        self.schedule(self.update_clock(clock, task, time.monotonic()))

    def remove_clock(self, clock: Gtk.Label) -> None:
        self.clocks.pop(clock, None)
        if not self.clocks:
            self.cancel_timer()

    def branch(self, cwd: str, *, live: bool = True) -> Branch:
        row = Branch(cwd)
        if state := self.worktrees.entries.get(cwd):
            if live:
                detach = state.subscribe(row.update)
                row.connect("destroy", lambda _: detach())
            else:
                row.update(state.current)
        return row

    def content(self, task: Task, *, live: bool = True) -> WorkspaceRow:
        row = WorkspaceRow(task.project, task.title)
        if task.attention or task.working or task.outcome:
            row.metadata.add(self.status(task))
        row.add(self.branch(task.cwd, live=live))
        if task.attention:
            row.add(label(task.attention, "request", 32))
        return row
