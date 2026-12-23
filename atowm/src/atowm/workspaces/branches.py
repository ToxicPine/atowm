"""Search a project's branch names, materialising only one page of GTK rows."""

from __future__ import annotations

from concurrent.futures import Future
from typing import TYPE_CHECKING

from atowm.projects import BranchListing, MissingBase, Project, RemoteBranch, WorktreeBase, base_name
from atowm.ui import glyphs
from atowm.ui.bindings import Gdk, GLib, Gtk, Pango
from atowm.ui.overlay import Results
from atowm.ui.picker import PickerRows
from atowm.ui.widgets import (
    ALT,
    CTRL,
    SHIFT,
    SHORTCUTS,
    Wheel,
    box,
    label,
    navigation_key,
    optical_label,
    picker,
    position_text,
    search_entry,
    selection_index,
)

if TYPE_CHECKING:
    from atowm.workspaces.create import Create


class BranchPicker:
    def __init__(self, form: Create, project: Project) -> None:
        self.form = form
        self.project = project
        self.request: BranchListing | None = None
        self.heads: dict[str, list[RemoteBranch]] = {}
        for head in project.tracking:
            self.heads.setdefault(head.remote, []).append(head)
        self.options: list[WorktreeBase] = []
        self.index: int | None = None
        self.offset = 0
        self.page_size = 1
        self.position = optical_label("", "position")
        form.header.add(self.position)
        self.input = box(spacing=8)
        self.entry = search_entry("Filter branches…")
        self.entry.get_accessible().set_name("Filter base branches")
        self.filter_handler = self.entry.connect("changed", self.filter)
        self.input.pack_start(self.entry, True, True, 0)
        self.remote = picker((name, name) for name in project.remotes)
        if "origin" in project.remotes:
            self.remote.set_active_id("origin")
        self.remote.get_accessible().set_name("Git remote to refresh")
        self.remote.connect("notify::popup-shown", lambda *_: form.held.clear())
        for cell in self.remote.get_cells():
            cell.set_property("ellipsize", Pango.EllipsizeMode.MIDDLE)
            cell.set_property("max-width-chars", 9)
        if len(project.remotes) > 1:
            self.input.add(self.remote)
        # A click through the dropdown must not also activate a covered field.
        self.scrim = Gtk.EventBox(visible_window=False)
        self.scrim.connect("button-press-event", self.dismiss)
        form.controls.add_overlay(self.scrim)
        self.menu = box(True, 4, "branchMenu")
        self.menu.add(self.input)
        form.controls.add_overlay(self.menu)
        self.place_handler = form.controls.connect("get-child-position", self.place)
        self.results = box(spacing=4, style="branchResults")
        self.menu.add(self.results)
        self.scroll = Results(form.ui.catalogue)
        self.rows = PickerRows(self.scroll)
        self.rows.set_activate_on_single_click(True)
        self.rows.connect("row-selected", self.selected)
        self.rows.connect("row-activated", lambda *_: self.accept())
        self.empty = label("", "emptyState")
        self.empty.set_size_request(-1, 40)
        self.empty.show()
        self.rows.set_placeholder(self.empty)
        self.results.pack_start(self.scroll, True, True, 0)
        # The scrollbar spans every match, while GTK only owns the visible rows.
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.EXTERNAL)
        self.adjustment = Gtk.Adjustment()
        self.bar = Gtk.Scrollbar(orientation=Gtk.Orientation.VERTICAL, adjustment=self.adjustment)
        self.bar.set_round_digits(0)
        self.results.add(self.bar)
        self.adjustment.connect("value-changed", self.scrolled)
        self.wheel = Wheel()
        self.scroll.connect("scroll-event", self.scroll_page)
        self.results.connect("destroy", self.cancel)

    def dismiss(self, *_: object) -> bool:
        self.form.show_details()
        return True

    def place(self, overlay: Gtk.Overlay, child: Gtk.Widget, rect: Gdk.Rectangle) -> bool:
        if child is not self.menu:
            return False
        anchor = self.form.base_button
        corner = anchor.translate_coordinates(
            overlay, anchor.get_allocated_width(), anchor.get_allocated_height()
        )
        if not corner:
            return False
        right, bottom = corner
        rect.width = max(anchor.get_allocated_width(), self.menu.get_preferred_width()[0])
        rect.height = self.menu.get_preferred_height()[1]
        rect.x = right - rect.width
        # The footer stays reachable even on a compact form without a preset.
        rect.y = min(bottom + 2, overlay.get_allocated_height() - rect.height - 4)
        return True

    @property
    def visible_index(self) -> int | None:
        if self.index is not None and self.offset <= self.index < self.offset + len(self.rows.entries):
            return self.index
        return None

    def update_hints(self, focus: Gtk.Widget | None = None) -> None:
        ready = self.visible_index is not None
        self.form.submit.set_sensitive(ready)
        focus = focus or self.form.window.get_focus()
        if focus and focus.is_ancestor(self.remote):
            hints = [("↑↓", "Remote")]
        else:
            hints = [("↑↓", "Move")] if self.options else []
            if ready:
                hints.append(("Enter", "Select"))
        if self.project.remotes and not self.request:
            hints.append(("F5", "Refresh"))
        if self.request:
            self.position.set_text("Refreshing…")
        elif self.visible_index is not None:
            self.position.set_text(position_text(self.visible_index, len(self.options)))
        else:
            self.position.set_text("")
        self.form.hint.set_hints(
            *hints,
            ("Esc", "Cancel"),
            ctrl=(("Ctrl+Enter", "Create from selection"),) if ready else (),
            shift=(("Shift+Tab", "Previous"),),
            alt=(("Alt+↑", "Close list"),),
        )

    def open(self, base: WorktreeBase | None) -> None:
        self.position.show()
        self.scrim.show()
        self.menu.show_all()
        with self.entry.handler_block(self.filter_handler):
            self.entry.set_text("")
        self.filter(keep=base, first=False)
        self.entry.grab_focus()

    def close(self) -> None:
        self.cancel()
        self.position.hide()
        self.scrim.hide()
        self.menu.hide()
        self.rows.replace([], self.content)

    def destroy(self) -> None:
        self.position.destroy()
        self.form.controls.disconnect(self.place_handler)
        self.scrim.destroy()
        self.menu.destroy()

    def filter(self, *_: object, keep: WorktreeBase | None = None, first: bool = True) -> None:
        query = self.entry.get_text().strip().casefold()
        self.options = [
            ref for ref in self.project.branches if not query or query in base_name(ref).casefold()
        ]
        for branches in self.heads.values():
            self.options.extend(b for b in branches if not query or query in b.name.casefold())
        self.empty.set_text("No matching branches" if query else "No local branches")
        self.index = 0 if first and self.options else None
        if keep is not None and keep in self.options:
            self.index = self.options.index(keep)
        self.refit()

    def refit(self) -> None:
        # On compact forms the menu opens over its trigger. Reserve both
        # rows there so the filter stays put when the match count changes.
        output = self.form.output
        compact = not self.form.local or (output and output.height < 470)
        self.page_size = 2 if compact else 3
        if not self.rows.entries:
            self.rows.replace(self.options[:1] or [""], self.content)
        row_height = self.rows.entries[0][1].get_preferred_height()[1]
        visible = self.page_size if compact else min(self.page_size, max(1, len(self.options)))
        self.scroll.set_min_content_height(visible * row_height)
        self.bar.set_visible(len(self.options) > self.page_size)
        self.adjustment.configure(
            (self.index or 0) // self.page_size * self.page_size,
            0,
            max(self.page_size, len(self.options)),
            1,
            self.page_size,
            self.page_size,
        )
        self.scrolled()

    def content(self, base: WorktreeBase) -> Gtk.Widget:
        row = box(spacing=8)
        check = glyphs.Icon(glyphs.CHECK, 16)
        check.set_opacity(float(base == self.form.base))
        row.add(check)
        name = label(base_name(base), "taskTitle", 48)
        name.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        row.pack_start(name, True, True, 0)
        row.add(label("Remote" if isinstance(base, RemoteBranch) else "Local", "path"))
        return row

    def select(self, index: int) -> None:
        self.index = index
        if self.offset <= index < self.offset + self.page_size:
            self.rows.select(index - self.offset)
        else:
            self.adjustment.set_value(index // self.page_size * self.page_size)

    def scrolled(self, *_: object) -> None:
        self.offset = round(self.adjustment.get_value())
        self.rows.replace(self.options[self.offset : self.offset + self.page_size], self.content)
        if (index := self.visible_index) is not None:
            self.rows.select(index - self.offset)
        else:
            self.rows.unselect_all()
            self.update_hints()

    def selected(self, _: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
        if row:
            self.index = self.offset + row.get_index()
            self.update_hints()

    def key(self, event: Gdk.EventKey, focus: Gtk.Widget | None) -> bool:
        key = navigation_key(event.keyval)
        modifiers = event.state & (SHORTCUTS | SHIFT)
        if key == Gdk.KEY_Escape or (modifiers == ALT and key == Gdk.KEY_Up):
            self.form.show_details()
            return True
        if key == Gdk.KEY_F5 and not modifiers:
            if not self.form.repeated:
                self.refresh()
            return True
        if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            if modifiers == CTRL or (not modifiers and focus is self.entry):
                self.accept(create=modifiers == CTRL)
                return True
        if modifiers & SHORTCUTS:
            return False
        if not self.options or (focus and focus.is_ancestor(self.remote)):
            return False
        current = self.visible_index
        if current is None and key in (Gdk.KEY_Down, Gdk.KEY_Up):
            index = self.offset if key == Gdk.KEY_Down else self.offset + len(self.rows.entries) - 1
        else:
            index = selection_index(
                key,
                current if current is not None else self.offset,
                len(self.options),
                self.page_size,
                focus,
            )
        if index is None:
            return False
        self.select(index)
        self.entry.grab_focus_without_selecting()
        return True

    def scroll_page(self, _: Gtk.Widget, event: Gdk.EventScroll) -> bool:
        step = self.wheel.step(event)
        if step:
            self.adjustment.set_value(self.adjustment.get_value() + step)
        return True

    def accept(self, *, create: bool = False) -> None:
        if (index := self.visible_index) is not None:
            self.form.show_details(self.options[index])
            if create:
                self.form.create()

    def cancel(self, *_: object) -> None:
        if self.request:
            self.request.cancel()
            self.set_request(None)

    def set_request(self, request: BranchListing | None) -> None:
        self.request = request
        self.remote.set_sensitive(request is None)
        self.update_hints()

    def refresh(self) -> None:
        remote = self.remote.get_active_id()
        if not remote or self.request:
            return
        focus = self.form.window.get_focus()
        if focus and (focus is self.remote or focus.is_ancestor(self.remote)):
            self.entry.grab_focus_without_selecting()
        request = BranchListing()
        self.set_request(request)

        def received(result: Future[list[RemoteBranch]]) -> None:
            if self.request is not request or self.form.closing:
                return
            self.set_request(None)
            try:
                branches = result.result()
                # Search and navigation stay live while the remote responds.
                current = self.options[self.index] if self.index is not None else None
                saved = self.form.base
                self.heads[remote] = branches

                def removed(base: WorktreeBase | None) -> bool:
                    return (
                        isinstance(base, RemoteBranch) and base.remote == remote and base not in branches
                    )

                if removed(saved):
                    self.form.base = None
                    self.form.preview()
                self.filter(keep=current, first=not self.options)
                if current and removed(current):
                    raise MissingBase(current)
                if saved and self.form.base is None:
                    raise MissingBase(saved)
                if not branches:
                    raise ValueError(f"No branches found on {remote}.")
            except MissingBase as error:
                self.form.notify_error("Base branch removed", str(error))
                return
            except (OSError, ValueError) as error:
                self.form.notify_error("Could not list branches", str(error))
                return
            if self.form.error_id:
                self.form.ui.notifications.remove(self.form.error_id)
                self.form.error_id = 0

        future = self.form.ui.pool.submit(self.project.list_remote, remote, request)
        future.add_done_callback(lambda f: GLib.idle_add(received, f))
