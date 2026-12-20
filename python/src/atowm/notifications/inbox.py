"""The same notifications, browsable after their previews have faded."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from atowm.notifications.feed import Notice
from atowm.notifications.widgets import NoticeHeader, NoticeScroll, one_line
from atowm.ui.bindings import Gdk, Gtk, Layer, Pango
from atowm.ui.motion import enabled
from atowm.ui.overlay import SearchOverlay
from atowm.ui.widgets import box, clipped_label, label, optical_label

if TYPE_CHECKING:
    from atowm.session.shell import Shell


class InboxRow(Gtk.Box):
    """The headline stays clickable while this message's details unfold below it."""

    def __init__(self, inbox: Inbox, item: Notice, index: int) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.get_style_context().add_class("inboxRow")
        self.item = item
        self.index = index
        target = Gtk.Button()
        target.get_style_context().add_class("noticeHeadline")
        target.set_can_focus(False)
        target.connect("clicked", lambda _: inbox.select(self.index))
        content = box(True, 3)
        self.header = NoticeHeader()
        self.header.update(item)
        content.add(self.header)
        subject = label(one_line(item.title or item.body), "subject", 44)
        subject.set_has_tooltip(False)
        content.add(subject)
        target.add(content)
        self.add(target)
        target.add_events(Gdk.EventMask.POINTER_MOTION_MASK)
        target.connect("motion-notify-event", self.hover, inbox)

        self.reveal = Gtk.Revealer()
        self.reveal.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        self.add(self.reveal)
        self.detail = box(True, 8, "noticeDetail")
        self.reveal.add(self.detail)
        if item.body:
            pane = Gtk.ScrolledWindow()
            pane.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            pane.set_propagate_natural_height(True)
            pane.set_max_content_height(88)
            pane.set_can_focus(False)
            message = label(item.body, "message")
            message.set_line_wrap(True)
            message.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
            message.set_max_width_chars(55)
            message.set_valign(Gtk.Align.START)
            message.set_selectable(True)
            message.set_can_focus(False)
            pane.add(message)
            self.detail.add(pane)
        strip = box(spacing=6, style="noticeActions")
        self.actions = box(spacing=strip.get_spacing())
        self.actions.set_homogeneous(True)
        choices = inbox.center.actions(item)
        for key, name in choices:
            action = Gtk.Button()
            action.get_style_context().add_class("primary" if key == "default" else "secondary")
            action.connect("clicked", lambda _, k=key: inbox.invoke(item.id, k))
            caption = one_line(name) or "Open"
            # A common line box keeps mixed-case actions on one baseline.
            text = clipped_label(caption, "actionLabel", 1)
            text.set_single_line_mode(True)
            text.set_xalign(0.5)
            action.add(text)
            action.set_size_request(104, -1)
            self.actions.pack_start(action, True, True, 0)
        if choices:
            # Long action lists can scroll sideways. Keep dismissal in reach.
            scroll = Gtk.ScrolledWindow()
            scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
            scroll.set_propagate_natural_height(True)
            scroll.set_can_focus(False)
            scroll.add(self.actions)
            strip.pack_start(scroll, True, True, 0)
        self.dismiss = Gtk.Button()
        self.dismiss.get_style_context().add_class("secondary")
        if choices:
            self.dismiss.get_style_context().add_class("cross")
        self.dismiss.set_tooltip_text("Dismiss  ·  Delete")
        self.dismiss.get_accessible().set_name("Dismiss notification")
        self.dismiss.connect("clicked", lambda _: inbox.remove(item.id))
        caption = optical_label("×", "actionLabel") if choices else label("Dismiss", "actionLabel")
        caption.set_xalign(0.5)
        self.dismiss.add(caption)
        strip.pack_end(self.dismiss, not choices, True, 0)
        self.detail.add(strip)

    def hover(self, _: Gtk.Widget, event: Gdk.EventMotion, inbox: Inbox) -> bool:
        # GTK can send motion when a new row slides beneath a stationary pointer.
        position = (event.x_root, event.y_root)
        if position != inbox.pointer and not event.state & Gdk.ModifierType.BUTTON1_MASK:
            inbox.pointer = position
            inbox.select(self.index)
        return False

    def choose(self, selected: bool, animate: bool) -> None:
        style = self.get_style_context()
        if selected:
            style.add_class("chosen")
        else:
            style.remove_class("chosen")
        if self.item.read:
            style.remove_class("unread")
            self.get_accessible().set_description("")
        else:
            style.add_class("unread")
            self.get_accessible().set_description("Unread")
        # A retiring button must never act on the newly selected notification.
        self.detail.set_sensitive(selected)
        self.reveal.set_transition_duration(165 if animate else 0)
        self.reveal.set_reveal_child(selected)


class Inbox(SearchOverlay):
    def __init__(self, ui: Shell, ident: int = 0, monitor: Gdk.Monitor | None = None) -> None:
        super().__init__(ui, "Notifications", "atowm-inbox", 588, ui.clear_prompt, monitor)
        self.center = ui.notifications
        self.index = 0
        self.ids: list[int] = []
        self.selected = ident
        self.first = 0
        self.visible: dict[int, InboxRow] = {}
        self.pointer: tuple[float, float] | None = None
        monitor = Layer.get_monitor(self.window)
        height = monitor.get_geometry().height if monitor else 720
        self.page = max(1, min(5, (height - 380) // 62))
        fields = box(True, 10, "fields")
        self.entry = Gtk.Entry(placeholder_text="Search notifications…")
        self.entry.get_accessible().set_name("Search notifications")
        fields.add(self.entry)
        self.rows = box(True, style="results")
        fields.add(self.rows)
        self.body.add(fields)
        footer = box(spacing=12, style="actions")
        footer.pack_start(
            label("↑ ↓   Select      Tab   Actions      Del   Dismiss      Esc   Close", "keys"),
            True,
            True,
            0,
        )
        self.position = label("", "keys")
        footer.add(self.position)
        self.body.add(footer)
        self.window.add_events(Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.SMOOTH_SCROLL_MASK)
        self.window.connect("scroll-event", self.scroll)
        self.wheel = NoticeScroll()
        self.filter(preserve=True)
        self.entry.connect("changed", self.filter)
        self.show(self.entry)
        # Keep the query stationary as messages of different heights unfold.
        self.body.set_valign(Gtk.Align.START)
        self.top_inset = max(0, (height - self.body.get_preferred_height()[1]) // 2)
        self.pose(self.transition.value)

    def refresh(self) -> None:
        if not self.closing:
            self.filter(preserve=True)

    def filter(self, *_: object, preserve: bool = False) -> None:
        words = self.entry.get_text().casefold().split()
        self.ids = []
        for item in reversed(self.center.feed.history.values()):
            text = f"{item.source} {item.title} {item.body}".casefold()
            if all(word in text for word in words):
                self.ids.append(item.id)
        index = min(self.index, len(self.ids) - 1) if preserve else 0
        if preserve and self.selected in self.ids:
            index = self.ids.index(self.selected)
        self.select(max(0, index), refresh=True)

    def select(self, index: int, *, refresh: bool = False) -> None:
        if self.closing or (not refresh and self.index == index):
            return
        if self.window.get_focus() != self.entry and (not refresh or self.selected not in self.ids):
            self.entry.grab_focus_without_selecting()
        size = len(self.ids)
        self.index = index
        self.selected = self.ids[index] if size else 0
        self.position.set_text(f"{index + 1} / {size}" if size else "")
        # Shift only at page boundaries. Hovering the last row must not recenter it.
        last_start = max(0, size - self.page)
        self.first = min(last_start, index, max(self.first, index - self.page + 1))
        if refresh or self.selected not in self.visible:
            self.populate()
        if size:
            item = self.center.feed.history[self.selected]
            if not item.read:
                item.read = True
                self.center.update_count()
            animate = not refresh and enabled(self.ui.catalogue)
            for ident, row in self.visible.items():
                row.choose(ident == self.selected, animate)

    def populate(self) -> None:
        items = self.center.feed.history
        page = self.ids[self.first : self.first + self.page]
        for ident, row in list(self.visible.items()):
            if ident not in page or row.item is not items[ident]:
                row.destroy()
                del self.visible[ident]
        if not self.visible:
            for child in self.rows.get_children():
                child.destroy()
        if not page:
            text = "No matching notifications" if items else "No notifications"
            self.rows.add(label(text, "historyEmpty"))
        for index, ident in enumerate(page):
            if ident not in self.visible:
                row = InboxRow(self, items[ident], self.first + index)
                self.rows.add(row)
                self.visible[ident] = row
            row = self.visible[ident]
            row.index = self.first + index
            self.rows.reorder_child(row, index)
        self.rows.show_all()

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

    def scroll(self, _: Gtk.Window, event: Gdk.EventScroll) -> bool:
        if not self.ids:
            return False
        if step := self.wheel.step(event):
            self.select(max(0, min(len(self.ids) - 1, self.index + step)))
        return True

    def cycle_action(self, backward: bool) -> None:
        row = self.visible[self.selected]
        targets: list[Gtk.Widget] = [self.entry, *row.actions.get_children(), row.dismiss]
        focus = self.window.get_focus()
        index = targets.index(focus) if focus in targets else 0
        targets[(index + (-1 if backward else 1)) % len(targets)].grab_focus()

    def key(self, win: Gtk.Window, event: Gdk.EventKey) -> bool:
        key = event.keyval
        if self.selected and key in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
            self.cycle_action(
                bool(event.state & Gdk.ModifierType.SHIFT_MASK) or key == Gdk.KEY_ISO_Left_Tab
            )
            return True
        if (index := self.navigation(key, self.index, len(self.ids))) is not None:
            self.select(index)
            return True
        if key == Gdk.KEY_Delete and self.selected:
            if win.get_focus() == self.entry and (
                self.entry.get_selection_bounds()
                or self.entry.get_position() < len(self.entry.get_text())
            ):
                return False
            self.remove(self.selected)
            return True
        if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            focus = win.get_focus()
            if isinstance(focus, Gtk.Button):
                focus.clicked()
            elif item := self.center.feed.history.get(self.selected):
                if "default" in dict(self.center.actions(item)):
                    self.invoke(self.selected, "default")
            return True
        return super().key(win, event)
