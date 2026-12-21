"""Reattach a surviving remote display after its local viewer was lost."""

from __future__ import annotations

from concurrent.futures import Future
from typing import TYPE_CHECKING

from atowm_viewer.client import RemoteSession, RequestError, sessions

from atowm.model import Task
from atowm.ui.bindings import GLib, Gtk
from atowm.ui.picker import Picker
from atowm.ui.widgets import box, clipped_label, label
from atowm.workspaces.activity import RemoteLocation

if TYPE_CHECKING:
    from atowm.session.shell import Shell


class Recovery(Picker[RemoteSession]):
    def __init__(self, ui: Shell, task: Task) -> None:
        super().__init__(
            ui, "Recover remote windows", "atowm-recover", "Search by name or ID…", "Recover"
        )
        self.task = task
        target = task.remote
        assert target
        self.windows: list[RemoteSession] = []
        self.message = "Checking for running windows…"
        self.details.get_style_context().add_class("summary")
        self.details.pack_start(RemoteLocation(target, ui.ssh), True, True, 0)
        self.rows.set_activate_on_single_click(True)
        self.present()
        future = ui.pool.submit(sessions, target, ui.ssh.control_path(target))
        future.add_done_callback(lambda f: GLib.idle_add(self.loaded, f))

    def loaded(self, future: Future[list[RemoteSession]]) -> None:
        if self.closing or not self.window.get_realized():
            return
        try:
            self.windows = [
                w for w in future.result() if (self.task.remote, w.session) not in self.ui.viewers
            ]
            self.message = "No matching windows" if self.windows else "No windows to recover"
        except Exception as error:
            self.message = (
                error.summary if isinstance(error, RequestError) else "Could not check remote windows"
            )
            self.empty.set_tooltip_text(str(error))
        self.filter()

    def filter(self, *_: object) -> None:
        query = self.entry.get_text().casefold().strip()
        self.replace(
            [w for w in self.windows if query in f"{w.name} {w.session}".casefold()], self.message
        )

    def content(self, item: RemoteSession) -> Gtk.Box:
        row = box(spacing=12)
        row.pack_start(clipped_label(item.name, "taskTitle", 44), True, True, 0)
        row.add(label(item.session[:8], "appDetail"))
        return row

    def accept(self) -> None:
        if not self.matches or self.closing:
            return
        window = self.matches[self.index]
        self.dismiss(after=lambda: self.ui.view_remote(self.task, window))
