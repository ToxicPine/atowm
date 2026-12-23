"""An inbox-style picker for the regular Wayland clipboard."""

from __future__ import annotations

import re
import time
from typing import TYPE_CHECKING

import cairo
from atowm_common.gtk import BODY_LINE, wrap_body

from atowm.clipboard.history import TITLE_LIMIT, Clip
from atowm.clipboard.watch import Clipboard
from atowm.notifications.widgets import NoticeHeader
from atowm.ui import glyphs
from atowm.ui.bindings import Gdk, Gtk
from atowm.ui.motion import RESIZE, enabled
from atowm.ui.overlay import VerticalScroll
from atowm.ui.picker import Picker
from atowm.ui.widgets import (
    CTRL,
    SHIFT,
    SHORTCUTS,
    TextLines,
    box,
    button,
    label,
    navigation_key,
    set_class,
)

if TYPE_CHECKING:
    from atowm.session.shell import Shell


class ClipRow(Gtk.Box):
    def __init__(self, clip: Clip) -> None:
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
        self.pin.set_visible(clip.pinned)
        header.add(self.pin)
        header.reorder_child(self.pin, 1)
        headline.add(header)
        self.collapsed = clip.title + " …" if clip.multiline and clip.title != "…" else clip.title
        self.title = title = label(self.collapsed, "subject", 44)
        title.set_has_tooltip(False)
        headline.add(title)
        self.add(headline)
        self.reveal = Gtk.Revealer()
        self.reveal.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        self.add(self.reveal)
        self.preview: VerticalScroll | None = None
        self.offset = 0.0
        set_class(self, "code", clip.kind == "Code")

    def build_detail(self, dialog: ClipboardDialog) -> None:
        self.detail = detail = box(True, 10)
        self.reveal.add(detail)
        if self.clip.thumbnail:
            self.image = image = Gtk.DrawingArea()
            image.connect("draw", self.draw_thumbnail)
            body = box(True, style="noticeBody")
            body.add(image)
            detail.add(body)
            self.get_style_context().add_class("hasBody")
        else:
            self.title.connect("size-allocate", self.preview_text, dialog)
            detail.connect("unmap", self.release_preview)
        self.strip = strip = box(style="noticeActions")
        actions = box(spacing=1, style="noticeChoices")
        self.restore = button("Restore", lambda _: dialog.accept(), style="defaultAction")
        self.toggle = Gtk.ToggleButton(label="Pin")
        self.toggle.set_tooltip_text("Pin or unpin  ·  Ctrl+P")

        def toggled(toggle: Gtk.ToggleButton) -> None:
            if toggle.get_active() != self.clip.pinned:
                dialog.pin()

        self.toggle.connect("toggled", toggled)
        self.delete = button("Delete", lambda _: dialog.delete(), "Delete  ·  Del")
        actions.add(self.restore)
        actions.add(self.toggle)
        strip.pack_start(actions, True, True, 0)
        remove = box(style="noticeChoices")
        remove.add(self.delete)
        strip.add(remove)
        detail.add(strip)
        self.update_pin()
        detail.show_all()

    def release_preview(self, *_: object) -> None:
        # A TextView keeps layout data for every paragraph. Release it once
        # the row has finished collapsing, including when filtered out.
        if self.preview and isinstance(self.preview.get_child(), Gtk.TextView):
            self.offset = self.preview.get_vadjustment().get_value()
            self.preview.destroy()
            self.preview = None

    def restore_offset(self, adjustment: Gtk.Adjustment) -> None:
        if self.offset and adjustment.get_upper() - adjustment.get_page_size() >= self.offset:
            adjustment.set_value(self.offset)
            self.offset = 0

    def draw_thumbnail(self, area: Gtk.DrawingArea, cr: cairo.Context) -> None:
        # A wide image must not impose its natural width on the overlay.
        thumbnail = self.clip.thumbnail
        assert thumbnail
        ratio = min(
            area.get_allocated_width() / thumbnail.get_width(),
            area.get_allocated_height() / thumbnail.get_height(),
            1,
        )
        cr.scale(ratio, ratio)
        Gdk.cairo_set_source_pixbuf(cr, thumbnail, 0, 0)
        cr.paint()

    def fit_preview(self, limit: int) -> None:
        # Keep the headline and actions visible even on short logical outputs.
        headline = self.get_preferred_height()[1] - self.reveal.get_preferred_height()[1]
        fixed = headline + self.strip.get_preferred_height()[1] + self.detail.get_spacing()
        space = max(BODY_LINE, limit - fixed)
        if thumbnail := self.clip.thumbnail:
            self.image.set_size_request(-1, min(space, thumbnail.get_height()))
        elif pane := self.preview:
            height = min(4, space // BODY_LINE) * BODY_LINE
            pane.set_min_content_height(-1)
            pane.set_max_content_height(height)
            pane.set_min_content_height(min(height, self.minimum))

    def preview_text(self, title: Gtk.Label, _: Gdk.Rectangle, dialog: ClipboardDialog) -> None:
        # Only lay out the selected text, once the headline has its actual width.
        if self.preview or not self.reveal.get_reveal_child():
            return
        clipped = len(self.clip.title) == TITLE_LIMIT or title.get_layout().is_ellipsized()
        text = self.clip.data.decode()
        if not clipped:
            text = text.partition("\n")[2]
        text = text.rstrip("\r\n")
        if not text:
            return
        self.preview = pane = VerticalScroll()
        pane.set_can_focus(False)
        # Wrap at the current width even if TextView was wider before a scale change.
        pane.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.AUTOMATIC)
        pane.set_propagate_natural_height(True)
        pane.get_style_context().add_class("noticeBody")
        if len(text) > 1024:
            # TextView lays out paragraphs incrementally. Bound wrapping work
            # even for a single unbroken token, without changing the stored clip.
            view = Gtk.TextView(editable=False, cursor_visible=False, can_focus=False)
            view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
            view.set_pixels_inside_wrap(5)
            view.set_pixels_above_lines(2)
            view.set_pixels_below_lines(3)
            view.get_style_context().add_class("message")
            view.get_buffer().set_text(re.sub(r"(.{512})(?=.)", r"\1\n", text))
            self.minimum = 4 * BODY_LINE
            pane.add(view)
            if self.offset:
                pane.get_vadjustment().connect("changed", self.restore_offset)
        else:
            body = label(text, "message")
            wrap_body(body)
            body.set_max_width_chars(55)
            body.set_valign(Gtk.Align.START)
            self.minimum = min(4, 1 + text.count("\n")) * BODY_LINE
            pane.add(body)
        self.detail.add(pane)
        self.detail.reorder_child(pane, 0)
        set_class(self, "hasBody", True)
        self.fit_preview(dialog.limit)
        dialog.update_hints()
        pane.show_all()

    def update_pin(self) -> None:
        self.pin.set_visible(self.clip.pinned)
        self.toggle.set_active(self.clip.pinned)

    def choose(self, selected: bool, animate: bool) -> None:
        set_class(self, "chosen", selected)
        self.title.set_text(self.clip.title if selected else self.collapsed)
        self.reveal.set_sensitive(selected)
        self.reveal.set_transition_duration(RESIZE if animate else 0)
        self.reveal.set_reveal_child(selected)
        if selected and not self.preview:
            self.title.queue_allocate()


class ClipboardDialog(Picker[Clip]):
    batch_size = 12

    def __init__(self, ui: Shell, history: Clipboard) -> None:
        super().__init__(ui, "Clipboard", "atowm-clipboard", "Search clipboard…", "Restore")
        self.bindings = (("↑↓", "Select"), ("Enter", "Restore"), ("Tab", "Actions"))
        self.history = history
        self.chosen: ClipRow | None = None
        self.previous_focus: Gtk.Widget | None = None
        self.review = self.confirmation(
            "Clear clipboard history?",
            ("This removes all saved clips, including pins.",),
            "Clear history",
            self.clear_history,
            self.back,
        )
        self.body.add(self.review)
        self.review.show_all()
        self.review.set_no_show_all(True)
        self.review.hide()
        # Under list pressure, allocate the whole expanded preview before scrolling.
        viewport = self.rows.get_parent()
        assert isinstance(viewport, Gtk.Viewport)
        viewport.set_vscroll_policy(Gtk.ScrollablePolicy.NATURAL)
        self.rows.expanding = True
        self.scroll.connect("notify::max-content-height", self.resize_preview)
        self.rows.set_name("clipboardRows")
        self.rows.set_activate_on_single_click(False)
        self.heading.set_tooltip_text("Ctrl+Shift+P  Pause or resume\nCtrl+Shift+Delete  Clear history")
        self.caption_state()
        self.history.prune()
        self.present()

    def caption_state(self) -> None:
        self.heading.set_text("CLIPBOARD PAUSED" if self.history.paused else "CLIPBOARD")
        self.update_hints()

    def update_hints(self) -> None:
        ctrl = []
        if self.chosen:
            ctrl.append(("Ctrl+P", "Unpin" if self.chosen.clip.pinned else "Pin"))
            if self.chosen.preview:
                ctrl.append(("Ctrl+↑↓", "Scroll"))
        self.hints.set_hints(
            *self.search_hints(),
            ctrl=tuple(ctrl),
            ctrl_shift=(
                ("Ctrl+Shift+P", "Resume" if self.history.paused else "Pause"),
                ("Ctrl+Shift+Del", "Clear history"),
            ),
        )

    def content(self, item: Clip) -> ClipRow:
        return ClipRow(item)

    def filter(self, *_: object, preserve: bool = False) -> None:
        if self.closing or self.busy or self.review.get_visible():
            return
        words = self.entry.get_text().casefold().split()
        items = self.history.items
        matches = [item for item in items if item.matches(words)]
        index = min(self.index, max(0, len(matches) - 1)) if preserve else 0
        if preserve and self.chosen and self.chosen.clip in matches:
            index = matches.index(self.chosen.clip)
        self.rows.prune({id(item) for item in items})
        self.replace(matches, "No matching clips" if items else "Clipboard history is empty", index)

    def resize_preview(self, *_: object) -> None:
        if self.chosen:
            self.chosen.fit_preview(self.limit)

    def selected(self, rows: Gtk.ListBox, row: Gtk.ListBoxRow | None, /) -> None:
        super().selected(rows, row)
        current = row.get_child() if row else None
        animate = enabled(self.ui.catalogue) and self.window.get_mapped()
        if self.chosen and self.chosen != current:
            self.chosen.choose(False, animate)
        self.chosen = current if isinstance(current, ClipRow) else None
        if self.chosen:
            if self.chosen.reveal.get_child() is None:
                self.chosen.build_detail(self)
            self.chosen.choose(True, animate)
            self.resize_preview()
            self.focus_order = (self.entry, self.chosen.restore, self.chosen.toggle, self.chosen.delete)
        else:
            self.focus_order = (self.entry,)
        self.update_hints()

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
                "Could not restore clipboard",
                lambda: self.history.restore(clip),
                lambda _: None,
                lambda _: None,
            )

    def tab_order(self) -> tuple[Gtk.Widget | None, ...]:
        return (self.cancel, self.confirm) if self.review.get_visible() else self.focus_order

    def show_review(self, reviewing: bool) -> None:
        self.compact = reviewing
        self.fit_width()
        for widget in (self.fields, self.position, self.footer):
            widget.set_visible(not reviewing)
        self.review.set_visible(reviewing)
        self.close.set_tooltip_text("Close" if reviewing else "Close  ·  Esc")

    def back(self, *_: object) -> None:
        self.show_review(False)
        self.refit()
        # New offers may have evicted the focused clip during confirmation.
        self.filter(preserve=True)
        focus, self.previous_focus = self.previous_focus, None
        if focus and focus != self.entry and focus.get_mapped() and focus.is_sensitive():
            focus.grab_focus()
        else:
            self.entry.grab_focus_without_selecting()

    def clear_history(self, *_: object) -> None:
        self.history.clear()
        self.previous_focus = None
        self.back()

    def key(self, win: Gtk.Window, event: Gdk.EventKey) -> bool:
        key = navigation_key(event.keyval)
        if self.review.get_visible():
            return self.confirmation_key(win, event)
        modifiers = event.state & (SHORTCUTS | SHIFT)
        if modifiers in (CTRL, CTRL | SHIFT):
            if self.chosen and self.chosen.preview and self.chosen.preview.scroll_key(key, BODY_LINE):
                return True
            # A single-line clip or image has no pane. Never let a preview
            # shortcut fall through to the picker's row navigation.
            if key in (
                Gdk.KEY_Up,
                Gdk.KEY_Down,
                Gdk.KEY_Page_Up,
                Gdk.KEY_Page_Down,
            ):
                return True
            if key in (Gdk.KEY_p, Gdk.KEY_P):
                if self.repeated:
                    return True
                if modifiers & SHIFT:
                    self.history.pause()
                    self.caption_state()
                else:
                    self.pin()
                return True
            if key == Gdk.KEY_Delete and modifiers & SHIFT:
                self.previous_focus = win.get_focus()
                self.show_review(True)
                self.cancel.grab_focus()
                return True
        if key == Gdk.KEY_Delete and self.chosen and not modifiers:
            if win.get_focus() == self.entry and (
                self.entry.get_selection_bounds()
                or self.entry.get_position() < len(self.entry.get_text())
            ):
                return False
            self.delete()
            return True
        return super().key(win, event)
