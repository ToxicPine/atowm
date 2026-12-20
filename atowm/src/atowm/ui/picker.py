"""Shared search picker geometry, selection and keyboard interaction."""

from __future__ import annotations

from typing import TYPE_CHECKING

from atowm.ui.bindings import Gdk, Gtk, Layer
from atowm.ui.overlay import SearchOverlay
from atowm.ui.widgets import label, selection_index

if TYPE_CHECKING:
    from atowm.session.shell import Shell


class Picker[T](SearchOverlay):
    def __init__(self, ui: Shell, title: str, namespace: str, placeholder: str, verb: str) -> None:
        hint = f"↑ ↓   Select      Enter   {verb}      Esc   Cancel"
        super().__init__(ui, title, namespace, placeholder, hint)
        self.matches: list[T] = []
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroll.get_style_context().add_class("results")
        self.rows = Gtk.ListBox()
        self.rows.set_name("workspaceRows")
        self.rows.connect("row-selected", self.selected)
        self.rows.connect("row-activated", lambda *_: self.accept())
        self.rows.connect("size-allocate", self.reveal)
        self.empty = label("", "emptyState")
        self.empty.set_valign(Gtk.Align.START)
        self.rows.set_placeholder(self.empty)
        self.scroll.add(self.rows)
        self.fields.add(self.scroll)

    def present(self, *, centered: bool = False) -> None:
        self.filter()
        self.show(self.entry)
        monitor = Layer.get_monitor(self.window)
        height = monitor.get_geometry().height if monitor else 720
        frame = self.body.get_preferred_height()[1] - self.scroll.get_preferred_height()[1]
        self.initial_height = max(80, min(624, height - 32) - frame)
        self.scroll.set_propagate_natural_height(True)
        self.entry.connect("changed", self.filter)
        if centered:
            self.fit_rows()
        else:
            # Switching and history share a fixed search position as results shrink.
            self.anchor_search()
            self.entry.connect("changed", self.anchor_search)

    def fit_rows(self) -> None:
        # GTK's limit covers content only, excluding the two border pixels.
        # Stop at a complete row when the list initially overflows.
        limit = self.initial_height - 2
        used = 0
        for row in self.rows.get_children():
            height = row.get_preferred_height()[1]
            if used + height > limit:
                break
            used += height
        self.scroll.set_max_content_height(used or limit)

    def anchor_search(self, *_: object) -> None:
        self.fit_rows()
        self.bottom_inset = max(0, self.initial_height - self.scroll.get_preferred_height()[1])
        self.pose(self.transition.value)

    def filter(self, *_: object) -> None:
        raise NotImplementedError

    def content(self, item: T, /) -> Gtk.Widget:
        raise NotImplementedError

    def accept(self) -> None:
        raise NotImplementedError

    def replace(self, matches: list[T], empty: str, index: int = 0) -> None:
        for child in self.rows.get_children():
            child.destroy()
        self.matches = matches
        for item in matches:
            row = Gtk.ListBoxRow()
            row.set_can_focus(False)
            row.add(self.content(item))
            self.rows.add(row)
        self.empty.set_text(empty)
        self.empty.show()
        self.rows.show_all()
        self.select(index)

    def select(self, index: int) -> None:
        if self.matches:
            self.rows.select_row(self.rows.get_row_at_index(index % len(self.matches)))
            self.reveal()
        else:
            self.selected(self.rows, None)

    def selected(self, _: Gtk.ListBox, row: Gtk.ListBoxRow | None, /) -> None:
        self.set_position(row.get_index() if row else 0, len(self.matches) if row else 0)

    def reveal(self, *_: object) -> None:
        if row := self.rows.get_selected_row():
            rect = row.get_allocation()
            self.scroll.get_vadjustment().clamp_page(rect.y, rect.y + rect.height)

    def key(self, win: Gtk.Window, event: Gdk.EventKey) -> bool:
        key = event.keyval
        if (index := selection_index(key, self.index, len(self.matches))) is not None:
            self.select(index)
            if win.get_focus() == self.close:
                self.entry.grab_focus_without_selecting()
            return True
        if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and win.get_focus() != self.close:
            self.accept()
            return True
        return super().key(win, event)
