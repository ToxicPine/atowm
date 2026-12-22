"""A search-first directory picker. Only the chosen path triggers Git discovery."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from atowm.environment import HOME
from atowm.model import Catalogue, remote_project
from atowm.projects import matches, short_path
from atowm.session.ssh import Connections
from atowm.ui.bindings import Gtk, Layer, Pango
from atowm.ui.overlay import Results
from atowm.ui.picker import PickerRows
from atowm.ui.widgets import (
    KeyHints,
    box,
    button,
    field_group,
    label,
    optical_label,
    position_text,
    search_entry,
    selection_index,
)
from atowm.workspaces.activity import RemoteLocation


class Selector:
    def __init__(
        self,
        catalogue: Catalogue,
        projects: list[str],
        ssh: Connections,
        choose: Callable[[str | None], None],
        browse: Callable[[Gtk.Button], None],
        on_select: Callable[[str | None], None],
    ) -> None:
        self.on_select = on_select
        self.projects = projects
        self.ssh = ssh
        self.choose = choose
        self.index = 0
        self.opens = True
        self.preset = False
        self.options: list[str | None] = []
        self.body = box(True, 12, "fields")
        search = box(spacing=8)
        self.entry = search_entry("Project, path or ssh://user@host…")
        self.entry.get_accessible().set_name("Project, directory or SSH address")
        search.pack_start(self.entry, True, True, 0)
        self.browse_button = button("Browse…", browse, style="secondary")
        search.add(self.browse_button)
        self.body.add(field_group("Project, directory or SSH address", search, focus=self.entry))
        self.scroll = Results(catalogue)
        self.rows = PickerRows(self.scroll)
        self.rows.connect("row-selected", self.selected)
        self.rows.connect("row-activated", lambda *_: self.accept())
        self.body.add(self.scroll)
        footer = box(spacing=8, style="actions")
        self.hint = KeyHints(clip=True)
        footer.pack_start(self.hint, True, True, 0)
        self.position = optical_label("", "position")
        self.go = button("", lambda _: self.accept(), style="primary")
        footer.add(self.go)
        self.page = box(True)
        self.page.add(self.body)
        self.page.add(footer)

    def present(self, window: Gtk.Window, body: Gtk.Box) -> None:
        # Measure while the picker is visible. Later the stack may be showing the browser.
        self.frame = body.get_preferred_height()[1] - self.scroll.get_preferred_height()[1]
        self.limit = self.scroll.available_height(window, self.frame)
        self.filter()
        self.entry.connect("changed", self.filter)

    def refit(self, window: Gtk.Window) -> None:
        self.limit = self.scroll.available_height(window, self.frame)
        self.page_size = self.rows.fit(self.limit)

    def filter(self, *_: object) -> None:
        query = self.entry.get_text().strip()
        self.options = []
        if not query:
            self.options.append(None)
        if query.startswith(("/", "~", "./", "../", "ssh://")) or query in (".", ".."):
            self.options.append(query)
        excluded = set(self.options)
        self.options.extend(p for p in matches(self.projects, query) if p not in excluded)
        if not self.options:
            self.options.append(query)
        self.rows.replace(self.options, self.content)
        self.page_size = self.rows.fit(self.limit)
        self.rows.select(0)

    def content(self, path: str | None) -> Gtk.Widget:
        if path and (remote := remote_project(path)):
            return RemoteLocation(remote, self.ssh if path in self.projects else None)
        inner = box(spacing=10)
        name = "Home" if path is None else Path(path).name or path
        detail = "~" if path is None else short_path(path)
        if path and path.startswith("ssh://"):
            name = "Remote workspace"
        elif path is not None and path not in self.projects:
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
        self.on_select(self.options[self.index])

    def update_actions(self, *, opens: bool, preset: bool) -> None:
        self.opens, self.preset = opens, preset
        caption = "Open" if opens else "Continue"
        if self.go.get_label() != caption:
            self.go.set_label(caption)

    def update_hints(self, focus: Gtk.Widget | None) -> None:
        action = ("↑↓", "Select")
        if focus is self.browse_button:
            action = ("Enter", "Browse")
        elif focus is self.go:
            action = ("Enter", self.go.get_label())
        elif isinstance(focus, Gtk.Button):
            action = ("Enter", "Close")
        self.hint.set_hints(
            action,
            ("Tab", "Move"),
            ("Esc", "Close"),
            ctrl=(("Ctrl+Enter", "Open"),) if not self.opens else (),
            shift=(("Shift+Enter", "Empty"),) if self.preset else (),
        )

    def selected_path(self) -> str | None:
        path = self.options[self.index]
        if path is not None and not path.startswith(("/", "~", "ssh://")):
            return str(HOME / path)
        return path

    def accept(self) -> None:
        self.choose(self.selected_path())

    def move(self, key: int, focus: Gtk.Widget | None) -> bool:
        index = selection_index(key, self.index, len(self.options), self.page_size, focus)
        if index is None:
            return False
        self.rows.select(index)
        self.entry.grab_focus_without_selecting()
        return True


class FolderBrowser(Gtk.Box):
    """Keep GTK folder navigation inside the workspace form, even in a narrow split."""

    def __init__(
        self,
        window: Gtk.Window,
        choose: Callable[[str], None],
        cancel: Callable[[Gtk.Button], None],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.chooser = Gtk.FileChooserWidget(action=Gtk.FileChooserAction.SELECT_FOLDER)
        self.chooser.set_current_folder(str(HOME))
        # The native places pane can request more than the monitor width.
        # Bound its natural size and allow narrow outputs to pan the chooser.
        self.view = Gtk.ScrolledWindow()
        self.view.set_overlay_scrolling(False)
        self.refit(window)
        self.view.add(self.chooser)
        fields = box(True, style="fields")
        fields.add(self.view)
        self.add(fields)

        def accept(_: Gtk.Widget) -> None:
            if path := self.chooser.get_filename():
                choose(path)

        self.chooser.connect("file-activated", accept)
        footer = box(spacing=8, style="actions")
        footer.pack_start(KeyHints(("Esc", "Back")), True, True, 0)
        footer.add(button("Cancel", cancel, style="secondary"))
        self.select = button("Select", accept, style="primary")
        footer.add(self.select)
        self.add(footer)

    def refit(self, window: Gtk.Window) -> None:
        # The frame owns the width. The native chooser can scroll horizontally.
        monitor = Layer.get_monitor(window)
        rect = monitor.get_geometry() if monitor else window.get_allocation()
        self.view.set_size_request(-1, min(456, max(1, rect.height - 184)))
