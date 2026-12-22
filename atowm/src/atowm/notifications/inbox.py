"""The same notifications, browsable after their previews have faded."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from atowm_common.gtk import BODY_LINE, wrap_body

from atowm.keybindings import Rows
from atowm.notifications.feed import Notice
from atowm.notifications.widgets import NoticeHeader, one_line
from atowm.ui import glyphs
from atowm.ui.bindings import Gdk, Gtk
from atowm.ui.motion import RESIZE, enabled
from atowm.ui.overlay import SearchOverlay, VerticalScroll
from atowm.ui.widgets import (
    SHORTCUTS,
    TextLines,
    box,
    clipped_label,
    label,
    selection_index,
    set_class,
)

if TYPE_CHECKING:
    from atowm.session.shell import Shell


class InboxRow(Gtk.Box):
    """The headline stays clickable while this message's details unfold below it."""

    def __init__(self, inbox: Inbox, item: Notice, index: int) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.get_style_context().add_class("inboxRow")
        self.inbox = inbox
        self.item = item
        self.index = index
        target = Gtk.Button()
        target.get_style_context().add_class("noticeHeadline")
        target.set_can_focus(False)
        target.connect("clicked", lambda _: inbox.select(self.index))
        content = TextLines()
        self.header = NoticeHeader()
        self.header.update(item)
        content.add(self.header)
        subject = label(one_line(item.title or item.body), "subject", 44)
        subject.set_has_tooltip(False)
        content.add(subject)
        target.add(content)
        self.add(target)
        self.reveal = Gtk.Revealer()
        self.reveal.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        self.add(self.reveal)

    def build_detail(self) -> None:
        item = self.item
        self.detail = box(True, 10, "noticeDetail")
        self.reveal.add(self.detail)
        if item.body:
            self.get_style_context().add_class("hasBody")
            pane = VerticalScroll()
            pane.get_style_context().add_class("noticeBody")
            pane.set_propagate_natural_height(True)
            # Reserve one line above the divider, with room for up to four.
            pane.set_min_content_height(BODY_LINE)
            pane.set_max_content_height(4 * BODY_LINE)
            pane.set_can_focus(False)
            message = label(item.body, "message")
            wrap_body(message)
            message.set_max_width_chars(55)
            message.set_valign(Gtk.Align.START)
            message.set_selectable(True)
            message.set_can_focus(False)
            pane.add(message)
            self.detail.add(pane)
        self.detail.add(self.action_strip())
        self.detail.show_all()

    def action_strip(self) -> Gtk.Box:
        inbox, item = self.inbox, self.item
        strip = box(style="noticeActions")
        self.actions = box(spacing=1, style="noticeChoices")
        choices = inbox.center.actions(item)
        for key, name in choices:
            caption = one_line(name) or "Open"
            action = Gtk.Button()
            action.get_accessible().set_name(caption)
            action.connect("clicked", lambda _, k=key: inbox.invoke(item.id, k))
            if key == "default":
                action.get_style_context().add_class("defaultAction")
                action.get_accessible().set_description("Default action")
            action.add(clipped_label(caption, "actionLabel", 32, tooltip_target=action))
            self.actions.add(action)

        # Let up to four labels ellipsize in place. With more choices, keep
        # them legible by scrolling at natural width, independently of ×.
        if len(choices) > 4:
            scroll = Gtk.ScrolledWindow()
            scroll.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.NEVER)
            scroll.set_overlay_scrolling(False)
            scroll.set_propagate_natural_height(True)
            scroll.set_can_focus(False)
            viewport = Gtk.Viewport()
            viewport.set_shadow_type(Gtk.ShadowType.NONE)
            viewport.set_hscroll_policy(Gtk.ScrollablePolicy.NATURAL)
            viewport.add(self.actions)
            scroll.add(viewport)
            adjustment = scroll.get_hadjustment()
            self.actions.set_focus_hadjustment(adjustment)

            def update_scrollbar(view: Gtk.Adjustment) -> None:
                # AUTOMATIC reserves height even when all the buttons fit.
                overflow = view.get_upper() > view.get_page_size()
                scroll.set_policy(
                    Gtk.PolicyType.ALWAYS if overflow else Gtk.PolicyType.EXTERNAL,
                    Gtk.PolicyType.NEVER,
                )

            adjustment.connect("changed", update_scrollbar)
            strip.pack_start(scroll, True, True, 0)
        elif choices:
            strip.pack_start(self.actions, True, True, 0)

        self.dismiss = Gtk.Button()
        self.dismiss.set_valign(Gtk.Align.START)
        self.dismiss.get_style_context().add_class("noticeDismiss")
        self.dismiss.set_tooltip_text("Dismiss  ·  Delete")
        self.dismiss.get_accessible().set_name("Dismiss notification")
        self.dismiss.connect("clicked", lambda _: inbox.remove(item.id))
        square = box(style="dismissSquare")
        square.pack_start(glyphs.Icon(glyphs.CLOSE), True, True, 0)
        self.dismiss.add(square)
        strip.pack_end(self.dismiss, False, False, 0)
        return strip

    def choose(self, selected: bool, animate: bool) -> None:
        set_class(self, "chosen", selected)
        set_class(self, "unread", not self.item.read)
        self.get_accessible().set_description("" if self.item.read else "Unread")
        if self.reveal.get_child() is None:
            if not selected:
                return
            self.build_detail()
        # A retiring button must never act on the newly selected notification.
        self.detail.set_sensitive(selected)
        self.reveal.set_transition_duration(RESIZE if animate else 0)
        self.reveal.set_reveal_child(selected)


class Inbox(SearchOverlay):
    batch_size = 12

    def __init__(self, ui: Shell, ident: int = 0, monitor: Gdk.Monitor | None = None) -> None:
        hints = (("↑↓", "Select"), ("Tab", "Actions"), ("Del", "Dismiss"))
        super().__init__(ui, "Notifications", "atowm-inbox", "Search notifications…", hints, monitor)
        self.center = ui.notifications
        self.ids: list[int] = []
        self.selected = ident
        self.offset: float | None = None
        self.by_id: dict[int, InboxRow] = {}
        self.rows = box(True)
        self.empty = label("", "emptyState")
        self.empty.set_no_show_all(True)
        self.rows.add(self.empty)
        self.count = 0
        # Allocate the full revealed detail even under list pressure. With the
        # default minimum policy the revealer clips the top of wrapped messages.
        viewport = Gtk.Viewport()
        viewport.set_shadow_type(Gtk.ShadowType.NONE)
        viewport.set_vscroll_policy(Gtk.ScrollablePolicy.NATURAL)
        viewport.add(self.rows)
        self.scroll.add(viewport)
        self.rows.connect("size-allocate", self.reveal)
        self.scroll.connect("size-allocate", self.reveal)
        self.outer.show_all()
        self.refit()
        self.filter(preserve=True)
        self.entry.connect("changed", self.filter)
        self.show(self.entry)

    def refit(self) -> None:
        super().refit()
        self.scroll.set_max_content_height(self.scroll.height_limit(self.window, self.body))

    def refresh(self) -> None:
        if self.closing:
            return
        # When browsing away from the open message, keep the view anchored
        # across insertions at the top instead of pulling it back to selection.
        if row := self.by_id.get(self.selected):
            view = self.scroll.get_vadjustment()
            rect = row.get_allocation()
            y = rect.y - view.get_value()
            self.offset = y if y + rect.height <= 0 or y >= view.get_page_size() else None
        self.filter(preserve=True)

    def filter(self, *_: object, preserve: bool = False) -> None:
        words = self.entry.get_text().casefold().split()
        items = self.center.feed.history
        if not words:
            self.ids = list(reversed(items))
        else:
            self.ids = []
            for item in reversed(items.values()):
                text = f"{item.source} {item.title} {item.body}".casefold()
                if all(word in text for word in words):
                    self.ids.append(item.id)
        index = min(self.index, len(self.ids) - 1) if preserve else 0
        if preserve and self.selected in self.ids:
            index = self.ids.index(self.selected)
        else:
            self.offset = None
        self.select(max(0, index), refresh=True)

    def select(self, index: int, *, refresh: bool = False) -> None:
        if self.closing or (not refresh and self.index == index):
            return
        previous = self.by_id.get(self.selected)
        size = len(self.ids)
        self.selected = self.ids[index] if size else 0
        self.set_position(index, size)
        if refresh:
            self.populate()
        else:
            self.offset = None
            self.extend_to(index + 1)
        # An app can replace a focused row while reusing its notification ID.
        if self.by_id.get(self.selected) is not previous and self.window.get_focus() not in (
            self.entry,
            self.close,
        ):
            self.entry.grab_focus_without_selecting()
        resize = refresh or self.scroll.resize_motion.tick is not None
        if size:
            item = self.center.feed.history[self.selected]
            if not item.read:
                item.read = True
                self.center.feed.hide(item.id)
                self.center.update_count()
            animate = not resize and enabled(self.ui.catalogue)
            if refresh:
                # Existing messages can also have been marked read elsewhere.
                for ident in self.ids[: self.count]:
                    self.by_id[ident].choose(ident == self.selected, animate)
            else:
                if previous:
                    previous.choose(False, animate)
                self.by_id[self.selected].choose(True, animate)
        if resize:
            self.scroll.fit(scrollable=bool(self.ids))
        self.scroll.revealed = None
        self.reveal()

    def reveal(self, *_: object) -> None:
        if row := self.by_id.get(self.selected):
            self.scroll.follow(row, offset=self.offset)

    @property
    def page_size(self) -> int:
        if len(self.ids) < 2:
            return 1
        # An open headline has less bottom padding. Measure a closed one,
        # excluding any detail that is still animating out.
        selected = self.by_id[self.selected]
        other = self.by_id[self.ids[0 if self.index else 1]]
        headline = other.get_allocated_height() - other.reveal.get_allocated_height()
        space = self.scroll.get_vadjustment().get_page_size() - selected.get_allocated_height()
        return 1 + max(0, int(space) // max(1, headline))

    def populate(self) -> None:
        items = self.center.feed.history
        # Keep filtered headlines in their original feed order. A replacement
        # can reuse an ID but must never reuse the old buttons or message.
        matching = set(self.ids)
        for ident, row in list(self.by_id.items()):
            if row.item is not items.get(ident):
                row.destroy()
                del self.by_id[ident]
            elif ident not in matching and row.get_visible():
                row.choose(False, False)
                row.hide()
                # Keep visible children contiguous for indexed insertion.
                self.rows.reorder_child(row, -1)
        self.empty.set_text("No matching notifications" if items else "No notifications")
        self.empty.set_visible(not self.ids)
        # Preserve already shown rows and the user's scroll anchor on arrivals.
        end = max(self.batch_size, self.index + 1)
        for index, ident in enumerate(self.ids):
            if (row := self.by_id.get(ident)) and row.get_visible():
                end = max(end, index + 1)
        self.count = 0
        self.extend_to(end)
        if self.count < len(self.ids):
            self.defer_rows(self.fill_rows)

    def extend_to(self, end: int) -> None:
        items = self.center.feed.history
        end = min(end, len(self.ids))
        for index in range(self.count, end):
            ident = self.ids[index]
            row = self.by_id.get(ident)
            if row is None:
                row = self.by_id[ident] = InboxRow(self, items[ident], index)
                self.rows.add(row)
                row.show_all()
            elif row.get_visible():
                row.index = index
                continue
            else:
                row.index = index
                row.show()
            self.rows.reorder_child(row, index)
            row.choose(False, False)
        self.count = max(self.count, end)

    def fill_rows(self) -> bool:
        self.extend_to(self.count + self.batch_size)
        return self.count < len(self.ids)

    def dismiss(self, *_: object, after: Callable[[], None] | None = None) -> None:
        def finish() -> None:
            if after:
                after()
            self.center.end_review()

        super().dismiss(after=finish)

    def remove(self, ident: int) -> None:
        if not self.closing and ident == self.selected:
            self.center.remove(ident)

    def invoke(self, ident: int, key: str) -> None:
        if ident != self.selected:
            return
        item = self.center.feed.history.get(ident)

        def activate() -> None:
            # A replacement during fade-out must not inherit an earlier click.
            if self.center.feed.history.get(ident) is item:
                self.center.invoke(ident, key)

        self.dismiss(after=activate)

    def has_default(self) -> bool:
        item = self.center.feed.history.get(self.selected)
        return item is not None and "default" in dict(self.center.actions(item))

    def search_hints(self) -> Rows:
        if self.window.get_focus() == self.entry and self.has_default():
            select, *actions = self.bindings
            return (select, ("Enter", "Activate"), *actions)
        return super().search_hints()

    def tab_order(self) -> tuple[Gtk.Widget, ...]:
        if not self.selected:
            return (self.entry,)
        row = self.by_id[self.selected]
        return (self.entry, *row.actions.get_children(), row.dismiss)

    def cycle_focus(self, backward: bool) -> None:
        super().cycle_focus(backward)
        if self.selected and (focus := self.window.get_focus()) and focus.is_ancestor(self.rows):
            # Wheel scrolling can leave the selected notification off screen.
            self.offset = None
            self.scroll.reveal(self.by_id[self.selected])

    def key(self, win: Gtk.Window, event: Gdk.EventKey) -> bool:
        if event.state & SHORTCUTS:
            return super().key(win, event)
        key = event.keyval
        if (
            index := selection_index(key, self.index, len(self.ids), self.page_size, win.get_focus())
        ) is not None:
            self.select(index)
            self.entry.grab_focus_without_selecting()
            return True
        if key == Gdk.KEY_Delete and self.selected and not event.state & Gdk.ModifierType.SHIFT_MASK:
            if win.get_focus() == self.entry and (
                self.entry.get_selection_bounds()
                or self.entry.get_position() < len(self.entry.get_text())
            ):
                return False
            self.remove(self.selected)
            return True
        if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and not isinstance(win.get_focus(), Gtk.Button):
            if self.has_default():
                self.invoke(self.selected, "default")
            return True
        return super().key(win, event)
