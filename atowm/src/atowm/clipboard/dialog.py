"""An inbox-style picker for the regular Wayland clipboard."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from atowm_common.gtk import BODY_LINE, wrap_body

from atowm.clipboard.history import Clip
from atowm.clipboard.watch import Clipboard, restore
from atowm.notifications.widgets import NoticeHeader
from atowm.ui import glyphs
from atowm.ui.bindings import Gdk, Gtk
from atowm.ui.motion import RESIZE, enabled
from atowm.ui.overlay import VerticalScroll
from atowm.ui.picker import Picker
from atowm.ui.widgets import TextLines, box, button, label, set_class

if TYPE_CHECKING:
    from atowm.session.shell import Shell


class ClipRow(Gtk.Box):
    def __init__(self, dialog: ClipboardDialog, clip: Clip) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.get_style_context().add_class("inboxRow")
        self.clip = clip
        headline = TextLines("noticeHeadline")
        header = NoticeHeader()
        header.source.set_text(clip.kind.upper())
        age = max(0, int(time.monotonic() - clip.stamp))
        header.timestamp.set_text(f"{age}s ago" if age < 60 else f"{age // 60}m ago")
        self.pin = glyphs.Icon(glyphs.PIN)
        self.pin.set_no_show_all(True)
        header.add(self.pin)
        header.reorder_child(self.pin, 1)
        headline.add(header)
        title = label(clip.title[:512], "subject", 44)
        title.set_has_tooltip(False)
        headline.add(title)
        self.add(headline)
        self.reveal = Gtk.Revealer()
        self.reveal.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        self.add(self.reveal)
        detail = box(True, 10)
        self.reveal.add(detail)
        if clip.thumbnail:
            image = Gtk.Image.new_from_pixbuf(clip.thumbnail)
            image.set_halign(Gtk.Align.START)
            image.get_style_context().add_class("noticeBody")
            detail.add(image)
        elif clip.body or len(clip.title) > 55:
            # Limit layout work even for large pastes. Search and restore use the full data.
            text = clip.data.decode() if len(clip.title) > 55 else clip.body
            text = text.rstrip("\r\n")
            body = label(text[:4096] + ("…" if len(text) > 4096 else ""), "message")
            wrap_body(body)
            body.set_max_width_chars(55)
            body.set_valign(Gtk.Align.START)
            pane = VerticalScroll()
            pane.set_can_focus(False)
            pane.set_propagate_natural_height(True)
            pane.set_min_content_height(min(4, 1 + text.count("\n")) * BODY_LINE)
            pane.set_max_content_height(4 * BODY_LINE)
            pane.get_style_context().add_class("noticeBody")
            pane.add(body)
            detail.add(pane)
        set_class(self, "hasBody", bool(detail.get_children()))
        set_class(self, "code", clip.kind == "Code")
        strip = box(style="noticeActions")
        actions = box(spacing=1, style="noticeChoices")
        self.restore = button("Restore", lambda _: dialog.accept(), style="defaultAction")
        self.toggle = button("", lambda _: dialog.pin(), "Pin or unpin  ·  Ctrl+P")
        self.delete = button("Delete", lambda _: dialog.delete(), "Delete  ·  Del")
        actions.add(self.restore)
        actions.add(self.toggle)
        strip.pack_start(actions, True, True, 0)
        remove = box(style="noticeChoices")
        remove.add(self.delete)
        strip.add(remove)
        detail.add(strip)
        self.update_pin()

    def update_pin(self) -> None:
        self.pin.set_visible(self.clip.pinned)
        self.toggle.set_label("Unpin" if self.clip.pinned else "Pin")

    def choose(self, selected: bool, animate: bool) -> None:
        set_class(self, "chosen", selected)
        self.reveal.set_sensitive(selected)
        self.reveal.set_transition_duration(RESIZE if animate else 0)
        self.reveal.set_reveal_child(selected)


class ClipboardDialog(Picker[Clip]):
    batch_size = 12
    bindings = (("↑↓", "Select"), ("Enter", "Restore"), ("Tab", "Actions"), ("Del", "Delete"))

    def __init__(self, ui: Shell, history: Clipboard) -> None:
        super().__init__(ui, "Clipboard", "atowm-clipboard", "Search clipboard…", "Restore")
        self.history = history
        self.chosen: ClipRow | None = None
        self.confirm = False
        # Under list pressure, allocate the whole expanded preview before scrolling.
        viewport = self.rows.get_parent()
        assert isinstance(viewport, Gtk.Viewport)
        viewport.set_vscroll_policy(Gtk.ScrollablePolicy.NATURAL)
        self.rows.set_name("clipboardRows")
        self.rows.set_activate_on_single_click(False)
        self.rows.connect("size-allocate", lambda *_: self.rows.reveal())
        self.heading.set_tooltip_text("Ctrl+Shift+P  Pause or resume\nCtrl+Shift+Delete  Clear history")
        self.caption_state()
        self.history.prune()
        self.present()

    def caption_state(self) -> None:
        self.heading.set_text("CLIPBOARD PAUSED" if self.history.paused else "CLIPBOARD")
        self.hints.set_hints(*self.bindings)

    def content(self, item: Clip) -> ClipRow:
        return ClipRow(self, item)

    def filter(self, *_: object, preserve: bool = False) -> None:
        if self.closing or self.busy:
            return
        words = self.entry.get_text().casefold().split()
        items = self.history.items
        matches = [item for item in items if item.matches(words)]
        index = min(self.index, max(0, len(matches) - 1)) if preserve else 0
        if preserve and self.chosen and self.chosen.clip in matches:
            index = matches.index(self.chosen.clip)
        self.rows.prune({id(item) for item in items})
        self.replace(matches, "No matching clips" if items else "Clipboard history is empty", index)
        # The selected row expands after allocation, like the notification inbox.
        self.scroll.set_max_content_height(self.limit)

    def selected(self, rows: Gtk.ListBox, row: Gtk.ListBoxRow | None, /) -> None:
        super().selected(rows, row)
        current = row.get_child() if row else None
        animate = enabled(self.ui.catalogue) and self.window.get_mapped()
        if self.chosen and self.chosen != current:
            self.chosen.choose(False, animate)
        self.chosen = current if isinstance(current, ClipRow) else None
        if self.chosen:
            self.chosen.choose(True, animate)
            self.focus_order = (self.entry, self.chosen.restore, self.chosen.toggle, self.chosen.delete)
        else:
            self.focus_order = (self.entry, self.close)

    def pin(self) -> None:
        if row := self.chosen:
            row.clip.pinned = not row.clip.pinned
            row.update_pin()
            self.history.prune()
            self.filter(preserve=True)

    def delete(self) -> None:
        if self.chosen:
            self.history.items.remove(self.chosen.clip)
            self.entry.grab_focus_without_selecting()
            self.filter(preserve=True)

    def accept(self) -> None:
        if self.chosen:
            clip = self.chosen.clip
            self.run_action(
                "Could not restore clipboard", lambda: restore(clip), lambda _: None, lambda _: None
            )

    def key(self, win: Gtk.Window, event: Gdk.EventKey) -> bool:
        key = event.keyval
        if self.confirm:
            if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
                self.history.clear()
                self.filter()
            self.confirm = False
            self.caption_state()
            return True
        if event.state & Gdk.ModifierType.CONTROL_MASK:
            if key in (Gdk.KEY_p, Gdk.KEY_P):
                if event.state & Gdk.ModifierType.SHIFT_MASK:
                    self.history.pause()
                    self.caption_state()
                else:
                    self.pin()
                return True
            if key == Gdk.KEY_Delete and event.state & Gdk.ModifierType.SHIFT_MASK:
                self.confirm = True
                self.heading.set_text("CLEAR ALL CLIPS?")
                self.hints.set_hints(("Enter", "Clear including pins"), ("Other key", "Cancel"))
                return True
        if key == Gdk.KEY_Delete and self.chosen:
            if win.get_focus() == self.entry and (
                self.entry.get_selection_bounds()
                or self.entry.get_position() < len(self.entry.get_text())
            ):
                return False
            self.delete()
            return True
        return super().key(win, event)
