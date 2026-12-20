"""Keyboard-first launch history and workspace close confirmation."""

from __future__ import annotations

import os
import shlex
import shutil
import time
from pathlib import Path
from typing import TYPE_CHECKING

from atowm.model import Launch, Task
from atowm.session.closing import focused
from atowm.ui.bindings import Gdk, Gtk, Pango
from atowm.ui.overlay import Overlay
from atowm.ui.widgets import box, button, label
from atowm.workspaces.activity import WorkspaceRow
from atowm.workspaces.picker import WorkspacePicker
from atowm.workspaces.selector import short_path

if TYPE_CHECKING:
    from atowm.session.shell import Shell


class History(WorkspacePicker[Launch]):
    def __init__(self, ui: Shell) -> None:
        super().__init__(
            ui,
            "Workspace history",
            "atowm-history",
            "Search history by title, project or directory…",
            "Resume",
        )
        self.rows.set_activate_on_single_click(False)
        self.details.get_style_context().add_class("summary")
        preview = box(True, 4)
        self.location = label("", "destination", 48)
        self.location.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self.command = label("", "combo", 48)
        preview.add(self.location)
        preview.add(self.command)
        self.details.pack_start(preview, True, True, 0)
        self.submit = button("Resume   ↵", lambda _: self.accept(), style="primary")
        self.submit.set_valign(Gtk.Align.CENTER)
        self.details.add(self.submit)
        self.present()

    def refresh(self) -> None:
        if self.closing:
            return
        origin = self.matches[self.index].origin if self.matches else None
        self.filter(origin=origin)
        self.anchor_search()

    def filter(self, *_: object, origin: str | None = None) -> None:
        words = self.entry.get_text().casefold().split()
        matches: list[Launch] = []
        paths = []
        for entry in self.ui.catalogue.history:
            name = f"{entry.title} {Path(entry.project).name} {entry.branch}".casefold()
            locations = f"{short_path(entry.project or entry.cwd)} {short_path(entry.cwd)}".casefold()
            if all(word in name for word in words):
                matches.append(entry)
            elif all(
                word in name
                or word in locations
                or (word.startswith("/") and word in entry.cwd.casefold())
                for word in words
            ):
                paths.append(entry)
        matches.extend(paths)
        index = next((i for i, entry in enumerate(matches) if entry.origin == origin), 0)
        empty = "No matching workspaces" if self.ui.catalogue.history else "No workspace history yet"
        self.replace(matches, empty, index)

    def content(self, entry: Launch) -> WorkspaceRow:
        return WorkspaceRow.saved(entry, time.strftime("%d %b  %H:%M", time.localtime(entry.saved)))

    def selected(self, listing: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
        super().selected(listing, row)
        self.submit.set_sensitive(row is not None)
        self.command.set_name("command")
        if row:
            entry = self.matches[self.index]
            self.location.set_text(short_path(entry.cwd))
            self.command.set_text(shlex.join(entry.command))
        else:
            self.location.set_text(
                "Clear the search to show all entries."
                if self.ui.catalogue.history
                else "Close a workspace to save its launch details."
            )
            self.command.set_text("")
        self.location.set_tooltip_text(self.location.get_text())
        self.command.set_tooltip_text(self.command.get_text())

    def accept(self) -> None:
        if not self.matches or self.closing:
            return
        entry = self.matches[self.index]
        task = entry.recreate()
        cwd = Path(task.cwd)
        exe = task.command[0]
        try:
            if not cwd.is_dir() or not os.access(cwd, os.X_OK):
                raise ValueError("Directory unavailable. Check the worktree path.")
            if not shutil.which(str(cwd / exe) if "/" in exe else exe):
                raise ValueError(f"Command unavailable · {exe}")
            self.ui.catalogue.add(task)
        except (OSError, ValueError) as exc:
            self.command.set_name("error")
            self.command.set_text(str(exc))
            self.command.set_tooltip_text(str(exc))
            return
        self.dismiss(after=lambda: self.ui.open(task))


class ConfirmClose(Overlay):
    def __init__(self, ui: Shell, task: Task | None) -> None:
        super().__init__(ui, "Close workspace", "atowm-close", 480, ui.clear_prompt)
        self.task = task
        self.plain_id = None if task else focused()["id"]
        body = box(True, 9, "fields")
        body.add(label(task.title if task else "Current desktop", "taskTitle", 43))
        body.add(label("Close every window here? Unsaved work may be lost."))
        if task and (task.project or any(e.origin == task.id for e in ui.catalogue.history)):
            body.add(label("Reopen from History  ·  Super+R", "path"))
        self.body.add(body)
        footer = box(spacing=8, style="actions")
        footer.pack_start(box(), True, True, 0)
        footer.add(button("Cancel   Esc", self.dismiss, style="secondary"))
        self.confirm = button("Close workspace   ↵", self.accept, style="primary")
        footer.add(self.confirm)
        self.body.add(footer)
        self.show(self.confirm)

    def key(self, win: Gtk.Window, event: Gdk.EventKey) -> bool:
        if event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            if win.get_focus() == self.confirm:
                self.accept()
            else:
                self.dismiss()
            return True
        return super().key(win, event)

    def accept(self, *_: object) -> None:
        self.dismiss(after=lambda: self.ui.close_workspace(self.task, self.plain_id))
