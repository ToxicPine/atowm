"""A search-first directory picker. Only the chosen path triggers Git discovery."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from atowm.model import Catalogue
from atowm.projects import matches
from atowm.ui.bindings import Gtk, Pango
from atowm.ui.overlay import Results
from atowm.ui.picker import PickerRows
from atowm.ui.widgets import (
    box,
    button,
    label,
    optical_label,
    position_text,
    search_entry,
    selection_index,
)


def short_path(path: str) -> str:
    try:
        return str(Path("~") / Path(path).relative_to(Path.home()))
    except ValueError:
        return path


class Selector:
    def __init__(
        self, catalogue: Catalogue, projects: list[str], choose: Callable[[str | None], None]
    ) -> None:
        self.projects = projects
        self.choose = choose
        self.index = 0
        self.options: list[str | None] = []
        self.body = box(True, 10, "fields")
        self.body.add(label("SEARCH PROJECTS OR ENTER A DIRECTORY", "field"))
        search = box(spacing=8)
        self.entry = search_entry("Project name or path…")
        self.entry.get_accessible().set_name("Project search or directory")
        search.pack_start(self.entry, True, True, 0)
        self.browse_button = button("Browse…", self.browse, style="secondary")
        search.add(self.browse_button)
        self.body.add(search)
        self.scroll = Results(catalogue)
        self.rows = PickerRows(self.scroll)
        self.rows.connect("row-selected", self.selected)
        self.rows.connect("row-activated", lambda *_: self.accept())
        self.body.add(self.scroll)
        footer = box(spacing=8, style="actions")
        self.hint = label("", "keys")
        footer.pack_start(self.hint, True, True, 0)
        self.position = optical_label("", "position")
        self.go = button("", lambda _: self.accept(), style="primary")
        footer.add(self.go)
        self.page = box(True)
        self.page.add(self.body)
        self.page.add(footer)

    def present(self, window: Gtk.Window, body: Gtk.Box) -> None:
        self.limit = self.scroll.height_limit(window, body)
        self.filter()
        self.entry.connect("changed", self.filter)

    def filter(self, *_: object) -> None:
        query = self.entry.get_text().strip()
        self.options = []
        if not query:
            self.options.append(None)
        if query.startswith(("/", "~", "./", "../")) or query in (".", ".."):
            self.options.append(query)
        excluded = set(self.options)
        self.options.extend(p for p in matches(self.projects, query) if p not in excluded)
        if not self.options:
            self.options.append(query)
        self.rows.replace(self.content(path) for path in self.options)
        self.page_size = self.rows.fit(self.limit)
        self.rows.select(0)

    def content(self, path: str | None) -> Gtk.Widget:
        inner = box(spacing=10)
        name = "Home" if path is None else Path(path).name or path
        detail = "Terminal in ~   ·   Super+Shift+N" if path is None else short_path(path)
        if path is not None and path not in self.projects:
            name = "Use directory"
            if not path.startswith(("/", "~")):
                detail = str(Path("~") / path)
        inner.add(label(name, "taskTitle", 20))
        hint = label(detail, "path", 32)
        hint.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        hint.set_xalign(1)
        inner.pack_start(hint, True, True, 0)
        return inner

    def selected(self, _: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
        if row is None:
            return
        self.index = row.get_index()
        self.position.set_text(position_text(self.index, len(self.options)))
        home = self.options[self.index] is None
        self.hint.set_text("↑ ↓  Select      " + ("Esc  Cancel" if home else "Ctrl+↵  Open defaults"))
        self.go.set_label("Open   ↵" if home else "Continue   ↵")

    def selected_path(self) -> str | None:
        path = self.options[self.index]
        if path is not None and not path.startswith(("/", "~")):
            return str(Path.home() / path)
        return path

    def accept(self) -> None:
        self.choose(self.selected_path())

    def move(self, key: int) -> bool:
        index = selection_index(key, self.index, len(self.options), self.page_size)
        if index is None:
            return False
        self.rows.select(index)
        self.entry.grab_focus_without_selecting()
        return True

    def browse(self, _: Gtk.Button) -> None:
        win = self.page.get_toplevel()
        win.hide()
        dialog = Gtk.FileChooserDialog(
            title="Register project", modal=True, action=Gtk.FileChooserAction.SELECT_FOLDER
        )
        dialog.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Select", Gtk.ResponseType.OK)
        folder = dialog.get_filename() if dialog.run() == Gtk.ResponseType.OK else None
        dialog.destroy()
        win.show()
        self.entry.grab_focus()
        if folder:
            self.choose(folder)
