"""Keyboard-first launch history and workspace close confirmation."""

from __future__ import annotations

import shlex
import shutil
import time
from pathlib import Path
from typing import TYPE_CHECKING

from atowm_common.gtk import wrap_body
from atowm_common.projects import check_directory

from atowm.model import Launch, Task, remote_project
from atowm.projects import short_path
from atowm.ui.bindings import Gdk, Gtk, Pango
from atowm.ui.overlay import Overlay
from atowm.ui.picker import Picker
from atowm.ui.widgets import KeyHints, TextLines, box, button, label
from atowm.workspaces.activity import WorkspaceRow

if TYPE_CHECKING:
    from atowm.session.shell import Shell


class History(Picker[Launch]):
    batch_size = 12

    def __init__(self, ui: Shell) -> None:
        super().__init__(
            ui,
            "Workspace history",
            "atowm-history",
            "Search history by title, project or directory…",
            "Resume",
        )
        self.heights: dict[tuple[bool, bool], int] = {}
        view = self.scroll.get_vadjustment()
        handler = view.connect("value-changed", self.scrolled)
        self.window.connect("destroy", lambda _: view.disconnect(handler))
        self.rows.set_activate_on_single_click(False)
        self.details.get_style_context().add_class("summary")
        preview = TextLines()
        self.location = label("", "destination", 48)
        self.location.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self.command = label("", "combo", 48)
        preview.add(self.location)
        preview.add(self.command)
        self.details.pack_start(preview, True, True, 0)
        self.submit = button("Resume", lambda _: self.accept(), style="primary")
        self.submit.set_valign(Gtk.Align.CENTER)
        self.details.add(self.submit)
        self.present(self.submit)

    def refresh(self) -> None:
        if self.busy or self.closing:
            return
        origin = self.matches[self.index].origin if self.matches else None
        self.rows.prune({id(entry) for entry in self.ui.catalogue.history})
        self.filter(origin=origin)

    def filter(self, *_: object, origin: str | None = None) -> None:
        words = self.entry.get_text().casefold().split()
        matches: list[Launch] = []
        paths = []
        for entry in self.ui.catalogue.history:
            if not words:
                matches.append(entry)
                continue
            name = entry.search_name
            if all(word in name for word in words):
                matches.append(entry)
                continue
            locations = entry.search_locations
            if remote := remote_project(entry.project):
                locations += " " + self.ui.ssh.name(remote).casefold()
            if all(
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
        timestamp = time.strftime("%d %b  %H:%M", time.localtime(entry.saved))
        return WorkspaceRow.saved(entry, timestamp, self.ui.ssh)

    def fill_rows(self) -> bool:
        # Empty rows are cheap enough to reserve in larger batches.
        self.extend_to(len(self.rows.entries) + 128)
        return len(self.rows.entries) < len(self.matches)

    def extend_to(self, end: int) -> None:
        # Reserve the full scroll range without building labels, icons and SSH
        # subscriptions for every launch. Each extra detail adds one line.
        start = len(self.rows.entries)
        self.rows.extend_to(self.matches, end, None)
        for index in range(start, len(self.rows.entries)):
            entry = self.matches[index]
            _, row = self.rows.entries[index]
            shape = bool(entry.branch), bool(remote_project(entry.project))
            if shape not in self.heights:
                self.populate(index)
                self.heights[shape] = row.get_preferred_height()[1]
            elif row.get_child() is None:
                row.set_size_request(-1, self.heights[shape])

    def populate(self, index: int) -> None:
        _, row = self.rows.entries[index]
        if row.get_child() is None:
            row.set_size_request(-1, -1)
            row.add(self.content(self.matches[index]))
            row.show_all()

    def populate_page(self, index: int) -> None:
        first = max(0, index - self.batch_size + 1)
        end = min(len(self.rows.entries), index + self.batch_size)
        for i in range(first, end):
            self.populate(i)

    def scrolled(self, adjustment: Gtk.Adjustment) -> None:
        if row := self.rows.get_row_at_y(int(adjustment.get_value())):
            self.populate_page(row.get_index())

    def selected(self, listing: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
        super().selected(listing, row)
        self.submit.set_sensitive(row is not None)
        if row:
            # A keyboard jump can precede the next allocation or scrollbar update.
            self.populate_page(self.index)
            entry = self.matches[self.index]
            self.location.set_text(short_path(entry.cwd))
            self.command.set_text(shlex.join(entry.command))
        else:
            self.location.set_text(
                "Clear the search to show all entries."
                if self.ui.catalogue.history
                else "Run atowm remember from a workspace controller."
            )
            self.command.set_text("")
        self.location.set_tooltip_text(self.location.get_text())
        self.command.set_tooltip_text(self.command.get_text())

    def accept(self) -> None:
        if not self.matches or self.busy or self.closing:
            return
        entry = self.matches[self.index]

        def prepare() -> Task:
            task = entry.recreate()
            cwd = Path(task.cwd)
            check_directory(cwd)
            if not task.command or not task.command[0]:
                raise ValueError("No launch command was saved for this workspace.")
            exe = task.command[0]
            if not shutil.which(str(cwd / exe) if "/" in exe else exe):
                raise ValueError(f"Command unavailable · {exe}")
            return task

        self.run_action("Could not resume workspace", prepare, self.ui.catalogue.add, self.ui.start)


class ConfirmClose(Overlay):
    compact = True

    def __init__(self, ui: Shell, task: Task) -> None:
        super().__init__(ui, "Close workspace", "atowm-close", ui.clear_prompt)
        self.task = task
        body = TextLines("fields")
        body.add(label("Close every window here? Unsaved work may be lost."))
        if task.remote:
            body.add(label("This also closes remote windows in this workspace.", "path"))
        if ui.keys.first("history") and any(e.origin == task.id for e in ui.catalogue.history):
            body.add(label("You can reopen this workspace from History.", "path"))
        for line in body.get_children():
            if isinstance(line, Gtk.Label):
                wrap_body(line)
        self.body.add(body)
        footer = box(spacing=8, style="actions")
        footer.pack_start(KeyHints(("Tab", "Move"), ("Esc", "Cancel"), clip=True), True, True, 0)
        self.cancel = button("Cancel", self.dismiss, style="secondary")
        footer.add(self.cancel)
        self.confirm = button("Close workspace", self.accept, style="primary")
        footer.add(self.confirm)
        self.body.add(footer)
        self.focus_order = (self.cancel, self.confirm)
        self.confirmation_focus(self.cancel, self.confirm)
        self.show(self.cancel)

    def key(self, win: Gtk.Window, event: Gdk.EventKey) -> bool:
        if event.keyval in (Gdk.KEY_Left, Gdk.KEY_Right):
            (self.cancel if event.keyval == Gdk.KEY_Left else self.confirm).grab_focus()
            return True
        return super().key(win, event)

    def accept(self, *_: object) -> None:
        def close() -> None:
            self.ui.close_workspace(self.task)

        self.dismiss(after=close)
