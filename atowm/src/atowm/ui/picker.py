"""Shared search picker geometry, selection and keyboard interaction."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

from atowm.ui.bindings import Gdk, Gtk
from atowm.ui.overlay import Overlay, Results, SearchOverlay
from atowm.ui.widgets import SHORTCUTS, KeyHints, box, label, selection_index

if TYPE_CHECKING:
    from atowm.session.shell import Shell


class PickerRows(Gtk.ListBox):
    """Keep complete rows visible while a picker resizes or moves its selection."""

    def __init__(self, scroll: Results) -> None:
        super().__init__()
        self.scroll = scroll
        self.expanding = False
        self.entries: list[tuple[object, Gtk.ListBoxRow]] = []
        self.filtered: dict[int, tuple[object, Gtk.ListBoxRow]] | None = None
        self.set_name("pickerRows")
        self.connect("size-allocate", self.reveal)
        # The viewport can finish animating after the list's final allocation.
        scroll.connect("size-allocate", self.reveal)
        scroll.add(self)

    def retain_snapshot(self, window: Gtk.Window) -> None:
        """Reuse filtered rows until the owning dialog is explicitly destroyed."""
        self.filtered = {}
        # Detached rows outlive their list. Release them while GTK and the
        # Python wrappers are still intact, before cyclic garbage collection.
        window.connect("destroy", self.clear_snapshot)

    def clear_snapshot(self, *_: object) -> None:
        # The viewport can unparent the list without destroying it. Release
        # visible rows too, so their icons stop listening to the remote menu.
        self.destroy()
        self.entries.clear()
        if self.filtered:
            for _item, row in self.filtered.values():
                row.destroy()
            self.filtered.clear()

    def prune(self, current: set[int]) -> None:
        """Discard obsolete visible and parked rows before reconciling a snapshot."""
        kept = []
        for item, row in self.entries:
            if id(item) in current:
                kept.append((item, row))
            else:
                row.destroy()
        self.entries = kept
        if self.filtered:
            for key in self.filtered.keys() - current:
                self.filtered.pop(key)[1].destroy()

    def replace[T](self, items: Sequence[T], content: Callable[[T], Gtk.Widget]) -> None:
        # Filtering keeps the same model objects. A new snapshot (including a
        # live workspace update) gets fresh widgets even if its title matches.
        if len(items) == len(self.entries) and all(
            item is prior for item, (prior, _) in zip(items, self.entries, strict=True)
        ):
            return
        old = {id(item): row for item, row in self.entries}
        wanted = set(map(id, items))
        # GTK clears the list's selection on removal but leaves the flag on
        # the row itself. Clear both before transferring or parking a row.
        self.unselect_all()
        for item, row in self.entries:
            if id(item) not in wanted and self.filtered is not None:
                self.remove(row)
                # Keep the object alive as long as its id is a cache key.
                self.filtered[id(item)] = item, row
            elif id(item) not in wanted or old[id(item)] is not row:
                row.destroy()
        self.entries = []
        for index, item in enumerate(items):
            row = old.pop(id(item), None)
            if row is None:
                row = self.insert_item(index, item, content)
            elif row.get_index() != index:
                self.remove(row)
                self.insert(row, index)
            self.entries.append((item, row))

    def insert_item[T](
        self, index: int, item: T, content: Callable[[T], Gtk.Widget] | None
    ) -> Gtk.ListBoxRow:
        if self.filtered and id(item) in self.filtered:
            _, row = self.filtered.pop(id(item))
        else:
            row = Gtk.ListBoxRow()
            row.set_can_focus(False)
            if content is not None:
                row.add(content(item))
            row.show_all()
        self.insert(row, index)
        return row

    def extend_to[T](
        self, items: Sequence[T], end: int, content: Callable[[T], Gtk.Widget] | None
    ) -> None:
        for index in range(len(self.entries), min(end, len(items))):
            item = items[index]
            self.entries.append((item, self.insert_item(index, item, content)))

    def fit(self, limit: int) -> int:
        # Leave the last visible row intact when more results require scrolling.
        used = 0
        count = 0
        for _, row in self.entries:
            height = row.get_preferred_height()[1]
            if header := row.get_header():
                height += header.get_preferred_height()[1]
            if used + height > limit:
                break
            used += height
            count += 1
        # Expanding rows need the full budget even when the closed rows fit exactly.
        self.scroll.set_max_content_height(limit if self.expanding else used or limit)
        self.scroll.fit(scrollable=count < len(self.entries))
        return max(1, count)

    def select(self, index: int) -> None:
        row = self.get_row_at_index(index)
        if row is not None and row == self.get_selected_row():
            # Retained selection can have a new index or result count.
            self.emit("row-selected", row)
        else:
            self.select_row(row)
        self.scroll.revealed = None
        self.reveal()

    def reveal(self, *_: object) -> None:
        if row := self.get_selected_row():
            self.scroll.follow(row, row.get_header())


class ChoicePicker(Overlay):
    """A live list of choices with a separate cursor and active checkmark."""

    compact = True

    def __init__(
        self, ui: Shell, title: str, namespace: str, verb: str, monitor: Gdk.Monitor | None = None
    ) -> None:
        super().__init__(ui, title, namespace, ui.clear_prompt, monitor)
        self.scroll = Results(ui.catalogue)
        self.rows = PickerRows(self.scroll)
        self.rows.set_can_focus(True)
        self.choices: tuple[str, ...] = ()
        self.rows.set_activate_on_single_click(True)
        self.rows.connect("row-activated", lambda _, row: self.choose(row.get_index()))
        self.message = label("Checking…", "emptyState", 30)
        self.message.set_size_request(-1, 40)
        self.message.show()
        self.rows.set_placeholder(self.message)
        fields = box(True, style="fields")
        fields.add(self.scroll)
        self.body.add(fields)
        self.page_size = 1
        self.verb = verb
        footer = box(spacing=12, style="actions")
        self.hints = KeyHints(clip=True)
        footer.pack_start(self.hints, True, True, 0)
        footer.add(KeyHints(("Esc", "Close")))
        self.body.add(footer)
        self.window.connect("set-focus", lambda _, focus: self.update_hints(focus))

    def replace_choices(
        self, names: tuple[str, ...], rows: Sequence[Gtk.Widget], active: int = 0
    ) -> None:
        # The checkmark follows the device. The cursor follows the user's choice,
        # including across a reorder, as long as the name remains unambiguous.
        index = active
        if selected := self.rows.get_selected_row():
            current = self.choices[selected.get_index()]
            if self.choices.count(current) == names.count(current) == 1:
                index = names.index(current)
        self.choices = names
        self.rows.replace(rows, lambda widget: widget)
        self.focus_order = (self.rows,) if names else ()
        if names:
            self.rows.select(index)
        else:
            self.close.grab_focus()
        self.refit()

    def unavailable(self, message: str) -> None:
        self.message.set_text(message)
        self.message.set_tooltip_text(message)
        self.replace_choices((), ())

    def update_hints(self, focus: Gtk.Widget | None) -> None:
        if not self.choices:
            self.hints.set_hints()
        elif focus == self.close:
            self.hints.set_hints(("Enter", "Close"), ("Tab", "List"))
        else:
            self.hints.set_hints(("↑↓", "Select"), ("Enter", self.verb), ("Tab", "Move"))

    def choose(self, index: int) -> None:
        raise NotImplementedError

    def refit(self) -> None:
        super().refit()
        self.page_size = self.rows.fit(self.scroll.height_limit(self.window, self.body))
        self.update_hints(self.window.get_focus())

    def key(self, win: Gtk.Window, event: Gdk.EventKey) -> bool:
        if event.state & SHORTCUTS:
            return super().key(win, event)
        key = event.keyval
        if row := self.rows.get_selected_row():
            index = selection_index(key, row.get_index(), len(self.rows.entries), self.page_size)
            if index is not None:
                self.rows.grab_focus()
                self.rows.select(index)
                return True
            if win.get_focus() != self.close and key in (
                Gdk.KEY_Return,
                Gdk.KEY_KP_Enter,
                Gdk.KEY_space,
                Gdk.KEY_KP_Space,
            ):
                self.choose(row.get_index())
                return True
        return super().key(win, event)


class Picker[T](SearchOverlay):
    # Large application menus can make all results searchable immediately
    # while creating offscreen GTK rows a few at a time.
    batch_size: int | None = None

    def __init__(self, ui: Shell, title: str, namespace: str, placeholder: str, verb: str) -> None:
        hints = (("↑↓", "Select"), ("Enter", verb), ("Tab", "Move"))
        super().__init__(ui, title, namespace, placeholder, hints)
        self.matches: list[T] = []
        self.rows = PickerRows(self.scroll)
        if self.batch_size:
            self.rows.retain_snapshot(self.window)
        self.rows.connect("row-selected", self.selected)
        self.rows.connect("row-activated", lambda *_: self.accept())
        self.empty = label("", "emptyState")
        self.empty.set_valign(Gtk.Align.START)
        self.rows.set_placeholder(self.empty)

    def present(self, *actions: Gtk.Button) -> None:
        self.focus_order = (self.entry, *actions)
        self.outer.show_all()
        self.limit = self.scroll.height_limit(self.window, self.body)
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
        self.matches = matches
        # Leave an already displayed prefix in place as the search narrows.
        end = self.batch_size
        if end and len(self.rows.entries) > end:
            for i, (prior, _) in enumerate(self.rows.entries):
                if i >= len(matches) or matches[i] is not prior:
                    break
                end = max(end, i + 1)
        self.rows.replace(matches[:end] if end else matches, self.content)
        if len(self.rows.entries) < len(matches):
            self.defer_rows(self.fill_rows)
        self.empty.set_text(empty)
        self.empty.show()
        self.select(index)
        self.page_size = self.rows.fit(self.limit)

    def refit(self) -> None:
        super().refit()
        self.limit = self.scroll.height_limit(self.window, self.body)
        self.page_size = self.rows.fit(self.limit)

    def extend_to(self, end: int) -> None:
        self.rows.extend_to(self.matches, end, self.content)

    def fill_rows(self) -> bool:
        assert self.batch_size
        self.extend_to(len(self.rows.entries) + self.batch_size)
        return len(self.rows.entries) < len(self.matches)

    def select(self, index: int) -> None:
        if self.matches:
            index %= len(self.matches)
            self.extend_to(index + 1)
            self.rows.select(index)
        else:
            self.selected(self.rows, None)

    def selected(self, _: Gtk.ListBox, row: Gtk.ListBoxRow | None, /) -> None:
        self.set_position(row.get_index() if row else 0, len(self.matches) if row else 0)

    def key(self, win: Gtk.Window, event: Gdk.EventKey) -> bool:
        if event.state & SHORTCUTS:
            return super().key(win, event)
        key = event.keyval
        focus = win.get_focus()
        if (
            index := selection_index(key, self.index, len(self.matches), self.page_size, focus)
        ) is not None:
            self.select(index)
            if focus != self.entry:
                self.entry.grab_focus_without_selecting()
            return True
        if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and not isinstance(focus, Gtk.Button):
            self.accept()
            return True
        return super().key(win, event)
