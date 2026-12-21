"""Shared task rows for the persistent rail and the numbered workspace selector."""

from __future__ import annotations

import time
from concurrent.futures import Future, ThreadPoolExecutor
from math import ceil
from pathlib import Path

from atowm_viewer import Target

from atowm.model import Launch, Task, remote_project
from atowm.projects import linked_head
from atowm.session.ssh import Connections
from atowm.ui import glyphs
from atowm.ui.bindings import Gio, GLib, Gtk, Pango
from atowm.ui.widgets import TextLines, box, label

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


class Detail(Gtk.Box):
    """A compact icon and a single, middle-ellipsized line under the title."""

    def __init__(self, glyph: glyphs.Glyph) -> None:
        super().__init__(spacing=5)
        icon = glyphs.Icon(glyph)
        icon.get_style_context().add_class("workspaceDetail")
        icon.set_size_request(12, 14)
        self.add(icon)
        self.name = label("", "workspaceDetail", 32)
        self.name.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self.pack_start(self.name, True, True, 0)
        icon.show()
        self.name.show()


class Device(Detail):
    def __init__(self, target: Target, ssh: Connections | None) -> None:
        super().__init__(glyphs.DEVICE)
        self.prefix = f"ssh -p {target.port} " if target.port else "ssh "
        if ssh:
            ssh.resolve(target, self.display)
        else:
            # The address is still being typed. Never run ssh -G on partial hostnames.
            self.display(target.destination)

    def display(self, name: str) -> None:
        self.name.set_text(self.prefix + name)
        self.name.set_tooltip_text(self.name.get_text())


def remote_path(target: Target, style: str, limit: int) -> Gtk.Label:
    path = label(target.path or "~", style, limit)
    path.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
    return path


class RemoteLocation(TextLines):
    def __init__(self, target: Target, ssh: Connections | None) -> None:
        super().__init__()
        self.add(remote_path(target, "taskTitle", 48))
        self.add(Device(target, ssh))


class Branch(Detail):
    def __init__(self, cwd: str) -> None:
        super().__init__(glyphs.BRANCH)
        self.cwd = cwd
        self.set_no_show_all(True)

    def display(self, branch: str) -> None:
        self.name.set_text(branch)
        self.name.set_tooltip_text(f"Worktree · {branch}\n{self.cwd}")
        self.show()


class Worktrees:
    """Discover each checkout off the GTK thread. Watch only linked worktree HEADs."""

    def __init__(self, pool: ThreadPoolExecutor) -> None:
        self.pool = pool
        self.rows: dict[str, set[Branch]] = {}
        self.branches: dict[str, str] = {}
        self.monitors: dict[str, Gio.FileMonitor] = {}
        self.closed = False

    def attach(self, cwd: str) -> Branch:
        row = Branch(cwd)
        if cwd not in self.rows:
            subscribers = self.rows[cwd] = set()
            self.pool.submit(linked_head, cwd).add_done_callback(
                lambda f: GLib.idle_add(self.discovered, cwd, subscribers, f)
            )
        self.rows[cwd].add(row)
        row.connect("destroy", self.detach)
        if cwd in self.branches:
            row.display(self.branches[cwd])
        return row

    def detach(self, row: Branch) -> None:
        subscribers = self.rows[row.cwd]
        subscribers.discard(row)
        if not subscribers:
            # Moving a row to another section can reattach it in the same GTK turn.
            GLib.idle_add(self.release, row.cwd)

    def release(self, cwd: str) -> None:
        if self.rows.get(cwd):
            return
        self.rows.pop(cwd, None)
        self.branches.pop(cwd, None)
        if monitor := self.monitors.pop(cwd, None):
            monitor.cancel()

    def discovered(self, cwd: str, subscribers: set[Branch], result: Future[Path | None]) -> None:
        if self.closed or self.rows.get(cwd) is not subscribers or not (head := result.result()):
            return
        try:
            monitor = Gio.File.new_for_path(str(head)).monitor_file(Gio.FileMonitorFlags.NONE, None)
            monitor.connect("changed", lambda *_: self.refresh(cwd, head))
            self.monitors[cwd] = monitor
        except GLib.Error:
            pass
        self.refresh(cwd, head)

    def refresh(self, cwd: str, head: Path) -> None:
        if self.closed or cwd not in self.rows:
            return
        try:
            ref = head.read_text(errors="replace").strip()
        except OSError:
            ref = ""
        branch = ref.removeprefix("ref: refs/heads/") if ref.startswith("ref: ") else ref[:8]
        self.branches[cwd] = branch or "Worktree"
        for row in self.rows[cwd]:
            row.display(self.branches[cwd])

    def stop(self) -> None:
        self.closed = True
        for monitor in self.monitors.values():
            monitor.cancel()


class WorkspaceRow(TextLines):
    """Project and status share a baseline. Only extra details extend the row."""

    def __init__(self, project: str, title: str, ssh: Connections) -> None:
        super().__init__("workspaceRow")
        self.metadata = box(spacing=8)
        remote = remote_project(project)
        if remote:
            self.project = remote_path(remote, "project", 32)
        else:
            name = (Path(project).name or "/") if project else "~"
            self.project = label(name, "project", 32)
            self.project.set_tooltip_text(project or str(Path.home()))
        self.metadata.pack_start(self.project, True, True, 0)
        self.add(self.metadata)
        self.headline = box(spacing=10)
        self.title = label(title, "taskTitle", 42)
        self.headline.pack_start(self.title, True, True, 0)
        self.add(self.headline)
        if remote:
            self.add(Device(remote, ssh))

    @classmethod
    def saved(cls, entry: Launch, timestamp: str, ssh: Connections) -> WorkspaceRow:
        row = cls(entry.project, entry.title, ssh)
        row.metadata.add(label(timestamp, "savedTime"))
        if entry.branch:
            branch = Branch(entry.cwd)
            branch.display(entry.branch)
            row.add(branch)
        return row


class Activity:
    def __init__(self, pool: ThreadPoolExecutor, ssh: Connections) -> None:
        self.ssh = ssh
        self.worktrees = Worktrees(pool)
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

    def content(self, task: Task) -> WorkspaceRow:
        row = WorkspaceRow(task.project, task.title, self.ssh)
        if task.attention or task.working or task.outcome:
            row.metadata.add(self.status(task))
        if not task.remote:
            row.add(self.worktrees.attach(task.cwd))
        if task.attention:
            row.add(label(task.attention, "request", 32))
        return row
