"""Shared search picker geometry, selection and keyboard interaction."""

from __future__ import annotations

from typing import TYPE_CHECKING

from atowm.ui.bindings import Gdk, Gtk, Layer
from atowm.ui.overlay import Results, SearchOverlay
from atowm.ui.widgets import label, selection_index

if TYPE_CHECKING:
    from atowm.session.shell import Shell


class PickerRows(Gtk.ListBox):
    """Keep complete rows visible while a picker resizes or moves its selection."""

    def __init__(self, scroll: Results) -> None:
        super().__init__()
        self.scroll = scroll
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.set_name("pickerRows")
        self.connect("size-allocate", self.reveal)
        scroll.add(self)

    def height_limit(self, window: Gtk.Window, body: Gtk.Box) -> int:
        monitor = Layer.get_monitor(window)
        height = monitor.get_geometry().height if monitor else 720
        frame = body.get_preferred_height()[1] - self.scroll.get_preferred_height()[1]
        # The content limit excludes the two border pixels.
        return max(80, min(624, height - 32) - frame) - 2

    def fit(self, limit: int, max_rows: int | None = None) -> int:
        # Leave the last visible row intact when more results require scrolling.
        used = 0
        count = 0
        for row in self.get_children()[:max_rows]:
            height = row.get_preferred_height()[1]
            if used + height > limit:
                break
            used += height
            count += 1
        self.scroll.set_max_content_height(used or limit)
        self.scroll.fit()
        return max(1, count)

    def select(self, index: int) -> None:
        self.select_row(self.get_row_at_index(index))
        self.reveal()

    def reveal(self, *_: object) -> None:
        if row := self.get_selected_row():
            rect = row.get_allocation()
            self.scroll.get_vadjustment().clamp_page(rect.y, rect.y + rect.height)


class Picker[T](SearchOverlay):
    def __init__(self, ui: Shell, title: str, namespace: str, placeholder: str, verb: str) -> None:
        hint = f"↑ ↓   Select      Enter   {verb}      Esc   Cancel"
        super().__init__(ui, title, namespace, placeholder, hint)
        self.matches: list[T] = []
        self.rows = PickerRows(self.scroll)
        self.rows.connect("row-selected", self.selected)
        self.rows.connect("row-activated", lambda *_: self.accept())
        self.empty = label("", "emptyState")
        self.empty.set_valign(Gtk.Align.START)
        self.rows.set_placeholder(self.empty)

    def present(self, *actions: Gtk.Button) -> None:
        self.focus_order = (self.entry, *actions, self.close)
        self.outer.show_all()
        self.limit = self.rows.height_limit(self.window, self.body)
        self.filter()
        self.entry.connect("changed", self.filter)
        self.show(self.entry)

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
        self.rows.fit(self.limit)

    def select(self, index: int) -> None:
        if self.matches:
            self.rows.select(index % len(self.matches))
        else:
            self.selected(self.rows, None)

    def selected(self, _: Gtk.ListBox, row: Gtk.ListBoxRow | None, /) -> None:
        self.set_position(row.get_index() if row else 0, len(self.matches) if row else 0)

    def cycle_focus(self, backward: bool) -> None:
        order: list[Gtk.Widget] = [w for w in self.focus_order if w.is_sensitive()]
        focus = self.window.get_focus()
        index = order.index(focus) if focus in order else 0
        target = order[(index + (-1 if backward else 1)) % len(order)]
        if target == self.entry:
            self.entry.grab_focus_without_selecting()
        else:
            target.grab_focus()

    def key(self, win: Gtk.Window, event: Gdk.EventKey) -> bool:
        key = event.keyval
        focus = win.get_focus()
        if (index := selection_index(key, self.index, len(self.matches))) is not None:
            self.select(index)
            if focus != self.entry:
                self.entry.grab_focus_without_selecting()
            return True
        if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            if isinstance(focus, Gtk.Button):
                focus.clicked()
            else:
                self.accept()
            return True
        shortcuts = (
            Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.MOD1_MASK | Gdk.ModifierType.SUPER_MASK
        )
        if not event.state & shortcuts:
            if key in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
                self.cycle_focus(
                    bool(event.state & Gdk.ModifierType.SHIFT_MASK) or key == Gdk.KEY_ISO_Left_Tab
                )
                return True
            if isinstance(focus, Gtk.Button) and key in (Gdk.KEY_space, Gdk.KEY_KP_Space):
                focus.clicked()
                return True
            if focus != self.entry and chr(Gdk.keyval_to_unicode(key)).isprintable():
                # Let GTK deliver the first typed character without replacing the query.
                self.entry.grab_focus_without_selecting()
        return super().key(win, event)
