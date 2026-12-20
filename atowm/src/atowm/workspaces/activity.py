"""Shared task rows for the persistent rail and the numbered workspace selector."""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from math import tau
from pathlib import Path

import cairo

from atowm.model import Catalogue, Launch, Task
from atowm.projects import linked_head
from atowm.ui.bindings import Gdk, Gio, GLib, Gtk, Pango
from atowm.ui.motion import enabled
from atowm.ui.widgets import box, label

STATUS_NAMES = {
    "attention": "Needs input",
    "running": "Working",
    "complete": "Done",
    "stopped": "Stopped",
    "failed": "Failed",
}


class StatusIcon(Gtk.DrawingArea):
    """Small stroke icons that do not depend on the installed icon theme."""

    def __init__(self, kind: str, *, animate: bool = False) -> None:
        super().__init__()
        self.kind = kind
        self.angle = 0.0 if animate else None
        if animate:
            self.add_tick_callback(self.rotate)
        self.set_size_request(14, 14)
        self.get_style_context().add_class(kind)
        self.connect("draw", self.paint)

    def rotate(self, _: Gtk.Widget, clock: Gdk.FrameClock) -> bool:
        self.angle = (clock.get_frame_time() % 1_000_000) * tau / 1_000_000
        self.queue_draw()
        return True

    def paint(self, widget: Gtk.DrawingArea, cr: cairo.Context) -> None:
        color = widget.get_style_context().get_color(widget.get_state_flags())
        cr.set_source_rgba(color.red, color.green, color.blue, color.alpha)
        cr.translate(widget.get_allocated_width() / 2, widget.get_allocated_height() / 2)
        cr.set_line_width(2.25 if self.kind == "complete" else 2)
        cr.set_line_cap(cairo.LineCap.ROUND)
        cr.set_line_join(cairo.LineJoin.ROUND)
        if self.kind == "complete":
            cr.move_to(-4.5, 0)
            cr.line_to(-1.5, 3)
            cr.line_to(4.5, -3.5)
        elif self.kind == "stopped":
            cr.rectangle(-3.5, -3.5, 7, 7)
        elif self.kind == "failed":
            cr.move_to(-3.5, -3.5)
            cr.line_to(3.5, 3.5)
            cr.move_to(-3.5, 3.5)
            cr.line_to(3.5, -3.5)
        elif self.kind == "attention":
            cr.arc(0, 0, 5.5, 0, tau)
            cr.move_to(0, -2.6)
            cr.line_to(0, 0.3)
            cr.move_to(0, 2.6)
            cr.line_to(0, 2.6)
        else:
            # A stationary, open ring keeps the running cue with reduced motion.
            cr.set_line_cap(cairo.LineCap.BUTT)
            if self.angle is not None:
                cr.rotate(self.angle)
            cr.arc(0, 0, 5, -tau * 3 / 8, tau / 4)
        cr.stroke()


def fork(widget: Gtk.DrawingArea, cr: cairo.Context) -> None:
    cr.translate(0, (widget.get_allocated_height() - 14) / 2)
    color = widget.get_style_context().get_color(widget.get_state_flags())
    cr.set_source_rgba(color.red, color.green, color.blue, color.alpha)
    cr.set_line_width(1.25)
    cr.move_to(2.5, 4)
    cr.rel_line_to(0, 6)
    cr.move_to(2.5, 9)
    cr.rel_line_to(7, -3)
    cr.rel_line_to(0, -2)
    cr.stroke()
    for x, y in ((2.5, 2.5), (9.5, 2.5), (2.5, 11.5)):
        cr.arc(x, y, 1.5, 0, tau)
        cr.stroke()


class Branch(Gtk.Box):
    def __init__(self, cwd: str) -> None:
        super().__init__(spacing=5)
        self.cwd = cwd
        self.set_no_show_all(True)
        icon = Gtk.DrawingArea()
        icon.get_style_context().add_class("branch")
        icon.set_size_request(12, 14)
        icon.connect("draw", fork)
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


class WorkspaceRow(Gtk.Box):
    """Project and status share a baseline. Only extra details extend the row."""

    def __init__(self, project: str, title: str) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        self.get_style_context().add_class("workspaceRow")
        self.metadata = box(spacing=8)
        self.project = label((Path(project).name or "/") if project else "~", "project", 32)
        self.project.set_tooltip_text(project or str(Path.home()))
        self.metadata.pack_start(self.project, True, True, 0)
        self.add(self.metadata)
        self.headline = box(spacing=10)
        self.title = label(title, "taskTitle", 42)
        self.headline.pack_start(self.title, True, True, 0)
        self.add(self.headline)

    def tag(self, text: str) -> None:
        self.headline.add(label(text.upper(), "group"))

    @classmethod
    def saved(cls, entry: Launch, timestamp: str) -> WorkspaceRow:
        row = cls(entry.project, entry.title)
        row.metadata.add(label(timestamp, "savedTime"))
        if entry.agent:
            row.tag("Independent display")
        if entry.branch:
            branch = Branch(entry.cwd)
            branch.display(entry.branch)
            row.add(branch)
        return row


class Activity:
    def __init__(self, catalogue: Catalogue, pool: ThreadPoolExecutor) -> None:
        self.catalogue = catalogue
        self.worktrees = Worktrees(pool)
        self.clocks: dict[Gtk.Label, Task] = {}
        self.timer: int | None = None

    def tick(self) -> bool:
        for clock, task in self.clocks.items():
            elapsed = task.elapsed
            if clock.get_text() != elapsed:
                clock.set_text(elapsed)
        return GLib.SOURCE_CONTINUE

    def stop(self) -> None:
        if self.timer is not None:
            GLib.source_remove(self.timer)
            self.timer = None
        self.worktrees.stop()

    def status(self, task: Task, *, show_time: bool = True) -> Gtk.Box:
        state = box(spacing=6)
        if task.attention:
            kind = "attention"
        elif task.working:
            kind = "running"
        elif task.outcome:
            kind = task.outcome
        else:
            return state
        icon = StatusIcon(kind, animate=kind == "running" and enabled(self.catalogue))
        icon.get_accessible().set_name(STATUS_NAMES[kind])
        state.set_tooltip_text(task.attention or STATUS_NAMES[kind])
        state.add(icon)
        if kind == "running" and show_time:
            clock = label(task.elapsed, "elapsed")
            state.add(clock)
            clock.connect("map", lambda w: self.add_clock(w, task))
            clock.connect("unmap", self.remove_clock)
        return state

    def add_clock(self, clock: Gtk.Label, task: Task) -> None:
        clock.set_text(task.elapsed)
        self.clocks[clock] = task
        if self.timer is None:
            self.timer = GLib.timeout_add(1000, self.tick)

    def remove_clock(self, clock: Gtk.Label) -> None:
        self.clocks.pop(clock, None)
        if not self.clocks and self.timer is not None:
            GLib.source_remove(self.timer)
            self.timer = None

    def content(self, task: Task, *, compact: bool = False) -> WorkspaceRow:
        row = WorkspaceRow(task.project, task.title)
        if task.attention or task.working or task.outcome:
            row.metadata.add(self.status(task))
        if compact:
            return row
        row.add(self.worktrees.attach(task.cwd))
        if task.attention:
            row.add(label(task.attention, "request", 32))
        return row
