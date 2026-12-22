"""Shared layer-shell frame, keyboard capture and reversible entrance."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from concurrent.futures import Future
from typing import TYPE_CHECKING

import cairo
from atowm_common.gtk import wrap_body
from atowm_common.projects import DirectoryError

from atowm.keybindings import Rows
from atowm.session import outputs
from atowm.theme.paint import bevel, fill
from atowm.ui import glyphs
from atowm.ui.bindings import Gdk, GLib, Gtk, Layer
from atowm.ui.motion import ENTER, EXIT, FEEDBACK, RESIZE, Transition, ease_in, enabled, phase
from atowm.ui.widgets import (
    SHORTCUTS,
    KeyHints,
    TextLines,
    box,
    button,
    label,
    navigation_key,
    optical_label,
    position_text,
    search_entry,
    set_class,
)

if TYPE_CHECKING:
    from atowm.model import Catalogue
    from atowm.session.shell import Shell


GUTTER = 16


class DialogFrame(Gtk.Box):
    """Keep the frame independent of the natural width of its current page."""

    def __init__(self) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.get_style_context().add_class("workspace")
        self.width = 1

    def do_get_preferred_width(self) -> tuple[int, int]:
        return self.width, self.width

    def do_get_preferred_width_for_height(self, height: int) -> tuple[int, int]:
        return self.width, self.width


class Overlay:
    compact = False

    def __init__(
        self,
        ui: Shell,
        title: str,
        namespace: str,
        on_close: Callable[[], None],
        monitor: Gdk.Monitor | None = None,
        *,
        title_button: Gtk.Button | None = None,
    ) -> None:
        self.ui = ui
        self.on_close = on_close
        self.focus_order: tuple[Gtk.Widget | None, ...] = ()
        self.search: Gtk.Entry | None = None
        self.error_id = 0
        self.busy = self.closing = False
        self.held: set[int] = set()
        self.repeated = False
        win = self.window = Gtk.Window(title=title, modal=True, decorated=False)
        win.set_visual(win.get_screen().get_rgba_visual())
        win.set_name("overlay")
        Layer.init_for_window(win)
        Layer.set_namespace(win, namespace)
        outputs.place(win, monitor or ui.focused_monitor)
        Layer.set_layer(win, Layer.Layer.OVERLAY)
        Layer.set_keyboard_mode(win, Layer.KeyboardMode.EXCLUSIVE)
        Layer.set_exclusive_zone(win, -1)
        for edge in (Layer.Edge.LEFT, Layer.Edge.RIGHT, Layer.Edge.TOP, Layer.Edge.BOTTOM):
            Layer.set_anchor(win, edge, True)
        win.connect("key-press-event", self.press)
        win.connect("key-release-event", self.release)
        # The release goes elsewhere if another surface takes the keyboard.
        win.connect("focus-out-event", lambda *_: self.held.clear())
        win.connect("delete-event", lambda *_: self.dismiss() or True)
        win.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        win.connect("button-press-event", self.outside)
        outer = self.outer = box(True)
        win.add(outer)
        frame = self.body = DialogFrame()
        self.fit_width()
        frame.set_halign(Gtk.Align.CENTER)
        frame.set_valign(Gtk.Align.CENTER)
        outer.pack_start(frame, True, True, 0)

        self.edge = Gtk.DrawingArea()
        self.edge.set_size_request(-1, 6)
        self.edge.connect("draw", self.draw_edge)
        frame.add(self.edge)
        self.header = box(spacing=16, style="workspaceTitle")
        self.caption = box(spacing=10)
        self.heading = optical_label(title.upper(), "heading", 40)
        self.heading.set_hexpand(title_button is None)
        self.caption.add(self.heading)
        if title_button is not None:
            title_button.add(self.caption)
        self.header.pack_start(title_button or self.caption, True, True, 0)
        self.close = Gtk.Button()
        self.close.get_style_context().add_class("dismiss")
        self.close.set_valign(Gtk.Align.CENTER)
        self.close.set_tooltip_text("Close  ·  Esc")
        self.close.connect("clicked", self.dismiss)
        self.close.add(glyphs.Icon(glyphs.CLOSE))
        self.close.get_accessible().set_name(f"Close {title}")
        self.header.pack_end(self.close, False, False, 0)
        frame.add(self.header)
        self.transition = Transition(win, self.pose)
        self.pose(0)

    @property
    def output(self) -> Gdk.Rectangle | None:
        monitor = Layer.get_monitor(self.window)
        return monitor.get_geometry() if monitor else None

    def fit_width(self) -> None:
        screen = output.width if (output := self.output) else 1024
        if self.compact:
            preferred = max(400, min(screen // 3, 480))
        else:
            preferred = max(588, min(screen // 2, 828))
        width = min(preferred, max(1, screen - 2 * GUTTER))
        if self.body.width != width:
            self.body.width = width
            self.body.queue_resize()

    def refit(self) -> None:
        """Update output-dependent dimensions after a monitor change."""
        self.fit_width()

    def show(self, focus: Gtk.Widget) -> None:
        self.ui.notifications.previews.cover(self.window)
        self.window.show_all()
        focus.grab_focus()
        self.transition.play(1, ENTER if enabled(self.ui.catalogue) else 0)

    def confirmation(
        self,
        question: str,
        details: Iterable[str],
        action: str,
        accept: Callable[[Gtk.Button], object],
        back: Callable[[Gtk.Button], object] | None = None,
    ) -> Gtk.Box:
        page = box(True)
        lines = TextLines("fields")
        self.question = label(question, "taskTitle")
        wrap_body(self.question)
        lines.add(self.question)
        for detail in details:
            line = label(detail, "path")
            wrap_body(line)
            lines.add(line)
        page.add(lines)
        buttons = box(spacing=8, style="actions")
        escape = "Back" if back else "Cancel"
        buttons.pack_start(KeyHints(("Tab", "Move"), ("Esc", escape), clip=True), True, True, 0)
        self.cancel = button("Cancel", back or self.dismiss, style="secondary")
        self.confirm = button(action, accept, style="primary")
        buttons.add(self.cancel)
        buttons.add(self.confirm)
        page.add(buttons)

        # Keep the safe default visible even when the dialog opens from a click.
        def changed(_: Gtk.Window, focus: Gtk.Widget | None) -> None:
            for control in (self.cancel, self.confirm):
                set_class(control, "current-field", focus is control)

        self.window.connect("set-focus", changed)
        return page

    def confirmation_key(self, win: Gtk.Window, event: Gdk.EventKey) -> bool:
        key = navigation_key(event.keyval)
        if key == Gdk.KEY_Escape:
            self.cancel.clicked()
            return True
        if not event.state & SHORTCUTS and key in (Gdk.KEY_Left, Gdk.KEY_Right):
            (self.cancel if key == Gdk.KEY_Left else self.confirm).grab_focus()
            return True
        # Bypass list shortcuts while a confirmation owns the dialog.
        return Overlay.key(self, win, event)

    def tab_order(self) -> Iterable[Gtk.Widget | None]:
        return self.focus_order

    def cycle_focus(self, backward: bool) -> None:
        # A child may still be visible after a device or its whole page has gone away.
        order = [w for w in (*self.tab_order(), self.close) if w and w.get_mapped() and w.is_sensitive()]
        if not order:
            return
        if backward:
            order.reverse()
        focus = self.window.get_focus()
        # Combo boxes delegate focus to an internal toggle.
        index = next(
            (i + 1 for i, w in enumerate(order) if focus and (focus == w or focus.is_ancestor(w))), 0
        )
        target = order[index % len(order)]
        self.window.set_focus_visible(True)
        if isinstance(target, Gtk.Entry):
            target.grab_focus_without_selecting()
        else:
            target.grab_focus()

    def press(self, win: Gtk.Window, event: Gdk.EventKey) -> bool:
        """Let one press choose, go back or delete once, even if the key is held down."""
        # The keycode survives a modifier released before its key.
        self.repeated = event.hardware_keycode in self.held
        self.held.add(event.hardware_keycode)
        if self.busy or self.closing:
            return True
        if self.repeated:
            if event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_Escape):
                return True
            if event.keyval in (Gdk.KEY_space, Gdk.KEY_KP_Space, Gdk.KEY_Delete):
                # Text fields keep native repeat, without reaching list actions.
                return not isinstance(win.get_focus(), (Gtk.Entry, Gtk.TextView))
        return self.key(win, event)

    def release(self, _: Gtk.Window, event: Gdk.EventKey) -> bool:
        self.held.discard(event.hardware_keycode)
        return False

    def key(self, win: Gtk.Window, event: Gdk.EventKey) -> bool:
        key = event.keyval
        if key in (Gdk.KEY_Tab, Gdk.KEY_KP_Tab, Gdk.KEY_ISO_Left_Tab):
            # Don't let GTK's default Ctrl+Tab traversal escape the current page.
            if not event.state & SHORTCUTS:
                self.cycle_focus(
                    key == Gdk.KEY_ISO_Left_Tab or bool(event.state & Gdk.ModifierType.SHIFT_MASK)
                )
            return True
        if key == Gdk.KEY_Escape:
            self.dismiss()
            return True
        if event.state & SHORTCUTS:
            return False
        focus = win.get_focus()
        if isinstance(focus, Gtk.Button) and key in (
            Gdk.KEY_Return,
            Gdk.KEY_KP_Enter,
            Gdk.KEY_space,
            Gdk.KEY_KP_Space,
        ):
            if focus.is_sensitive():
                focus.clicked()
            return True
        if (
            self.search
            and self.search.get_mapped()
            and focus != self.search
            and chr(Gdk.keyval_to_unicode(key)).isprintable()
        ):
            # Let GTK deliver the original character at the existing insertion point.
            self.search.grab_focus_without_selecting()
        return False

    def notify_error(self, title: str, detail: str) -> None:
        self.error_id = self.ui.notifications.error(title, detail, self.error_id, dialog=self.window)

    def dismiss_error(self, title: str, detail: str) -> None:
        self.dismiss(after=lambda: self.notify_error(title, detail))

    def freeze(self) -> None:
        self.busy = True
        # Inherited sensitivity preserves each field's own disabled state and content.
        self.body.set_sensitive(False)

    def run_action[T](
        self,
        error_title: str,
        prepare: Callable[[], T],
        commit: Callable[[T], None],
        after: Callable[[T], None],
        *,
        dismiss_on_error: bool = False,
        finish_detached: bool = False,
    ) -> None:
        """Run one blocking operation off-thread, then commit and dismiss on GTK."""
        if self.busy or self.closing:
            return
        focus = self.window.get_focus()
        self.freeze()

        def finish(callback: Callable[[], None]) -> None:
            if not finish_detached:
                self.dismiss(after=callback)
            elif not self.window.get_realized():
                callback()
            else:
                # Output loss can also interrupt the dismissal animation.
                # Wait for the shell to release the form in either close path.
                self.window.connect("destroy", lambda *_: GLib.idle_add(callback))
                self.dismiss()

        def failed(error: Exception) -> None:
            self.busy = False
            detail = str(error) or "The operation could not be completed."
            if finish_detached and not self.window.get_realized():
                self.error_id = self.ui.notifications.error(error_title, detail, self.error_id)
                return
            if dismiss_on_error:
                finish(lambda: self.notify_error(error_title, detail))
                return
            self.body.set_sensitive(True)
            if isinstance(focus, Gtk.Entry):
                focus.grab_focus_without_selecting()
            elif focus:
                focus.grab_focus()
            title = "Cannot open project" if isinstance(error, DirectoryError) else error_title
            self.notify_error(title, detail)

        def complete(result: Future[T]) -> None:
            # A worktree may already exist on disk when its output disconnects.
            if not self.window.get_realized() and not finish_detached:
                return
            try:
                value = result.result()
                commit(value)
            except Exception as error:
                failed(error)
                return
            if self.error_id:
                self.ui.notifications.remove(self.error_id)
            self.busy = False
            finish(lambda: after(value))

        try:
            future = self.ui.pool.submit(prepare)
        except RuntimeError as error:
            failed(error)
            return
        future.add_done_callback(lambda result: GLib.idle_add(complete, result))

    def draw_edge(self, widget: Gtk.DrawingArea, cr: cairo.Context) -> None:
        width = widget.get_allocated_width()
        fill(cr, "shadow", 0, 0, width, 6)
        bevel(cr, "enamelLight", (0, 1.5), (width, 1.5))
        bevel(cr, "glassLight", (0, 4), (width * self.transition.value, 4), width=2)

    def pose(self, progress: float) -> None:
        # Dim the desktop before the form resolves. Keep its final hit targets
        # stationary for the last third of the entrance.
        self.outer.set_opacity(phase(progress, 0, 0.78))
        self.body.set_opacity(phase(progress, 0.04, 0.94))
        self.edge.queue_draw()
        lift = round(5 * (1 - phase(progress, 0, 0.86)))
        self.body.set_margin_top(10 + lift)
        self.body.set_margin_bottom(10 - lift)

    def outside(self, win: Gtk.Window, event: Gdk.EventButton) -> bool:
        if event.window == win.get_window():
            rect = self.body.get_allocation()
            if not (
                rect.x <= event.x < rect.x + rect.width and rect.y <= event.y < rect.y + rect.height
            ):
                self.dismiss()
        return False

    def dismiss(self, *_: object, after: Callable[[], None] | None = None) -> None:
        if self.busy or self.closing:
            return
        self.closing = True

        def finish() -> None:
            self.window.destroy()
            self.on_close()
            if after:
                after()

        self.transition.play(0, EXIT if enabled(self.ui.catalogue) else 0, finish, curve=ease_in)


class VerticalScroll(Gtk.ScrolledWindow):
    """Give overflowing lists a gutter without covering text or controls."""

    def __init__(self) -> None:
        super().__init__()
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.set_overlay_scrolling(False)

    def scroll_key(self, key: int, step: int) -> bool:
        key = navigation_key(key)
        adjustment = self.get_vadjustment()
        page = adjustment.get_page_size()
        if key in (Gdk.KEY_Home, Gdk.KEY_End):
            adjustment.set_value(0 if key == Gdk.KEY_Home else adjustment.get_upper() - page)
            return True
        delta = {
            Gdk.KEY_Up: -step,
            Gdk.KEY_Down: step,
            Gdk.KEY_Page_Up: -page,
            Gdk.KEY_Page_Down: page,
        }.get(key)
        if delta:
            adjustment.set_value(adjustment.get_value() + delta)
            return True
        return False

    def reveal(self, row: Gtk.Widget, header: Gtk.Widget | None = None) -> None:
        rect = row.get_allocation()
        top = header.get_allocation().y if header else rect.y
        self.get_vadjustment().clamp_page(top, rect.y + rect.height)


class Results(VerticalScroll):
    """Clip changing rows while the centered dialog eases to its new height."""

    def __init__(self, catalogue: Catalogue) -> None:
        super().__init__()
        self.catalogue = catalogue
        self.get_style_context().add_class("results")
        self.set_propagate_natural_height(True)
        self.resize_motion = Transition(self, lambda height: self.set_size_request(-1, round(height)))
        self.target = 0
        self.revealed: tuple[int, int, int] | None = None
        self.connect("unmap", self.reset_size)

    def follow(
        self, row: Gtk.Widget, header: Gtk.Widget | None = None, *, offset: float | None = None
    ) -> None:
        # Appending offscreen rows reallocates the list. Preserve manual
        # scrolling until the selection or viewport actually moves.
        rect = row.get_allocation()
        bounds = rect.y, rect.height, self.get_allocated_height()
        if bounds == self.revealed:
            return
        self.revealed = bounds
        if offset is None:
            self.reveal(row, header)
        else:
            self.get_vadjustment().set_value(rect.y - offset)

    def height_limit(self, window: Gtk.Window, body: Gtk.Box) -> int:
        return self.available_height(
            window, body.get_preferred_height()[1] - self.get_preferred_height()[1]
        )

    @staticmethod
    def available_height(window: Gtk.Window, frame: int) -> int:
        monitor = Layer.get_monitor(window)
        height = monitor.get_geometry().height if monitor else 720
        # The content limit excludes the two border pixels.
        return max(80, min(624, height - 32) - frame) - 2

    def reset_size(self, *_: object) -> None:
        # A hidden stack page stops receiving ticks. Don't resume a stale
        # resize when the user returns from the project details.
        self.resize_motion.stop()
        self.natural_size()

    def natural_size(self) -> None:
        self.set_size_request(-1, -1)
        self.set_propagate_natural_height(True)

    def fit(self, *, scrollable: bool) -> None:
        # Measure without the previous request, then start from the last painted
        # height. A second keystroke can reverse a resize before it finishes.
        current = self.get_allocated_height()
        # An automatic scrollbar imposes its two steppers and thumb as a
        # minimum height, leaving a blank strip below short results.
        policy = Gtk.PolicyType.AUTOMATIC if scrollable else Gtk.PolicyType.EXTERNAL
        self.set_policy(Gtk.PolicyType.NEVER, policy)
        self.natural_size()
        if not self.get_mapped() or current <= 1 or not enabled(self.catalogue):
            self.resize_motion.stop()
            return
        target = self.get_preferred_height_for_width(self.get_allocated_width())[1]
        # A one-pixel rounding difference can disappear on the next allocation.
        if abs(target - current) <= 1:
            self.resize_motion.stop()
            return
        self.set_propagate_natural_height(False)
        self.set_size_request(-1, current)
        if self.resize_motion.tick is not None and target == self.target:
            return
        self.target = target
        self.resize_motion.value = current
        # Respond on the first frame even during rapid typing. Small corrections
        # should settle sooner than replacing a whole page of results.
        duration = min(RESIZE, FEEDBACK + abs(target - current) // 4)
        self.resize_motion.play(target, duration, self.natural_size)


class SearchOverlay(Overlay):
    """Shared search field, results area and keyboard hints for list dialogs."""

    def __init__(
        self,
        ui: Shell,
        title: str,
        namespace: str,
        placeholder: str,
        hints: Rows,
        monitor: Gdk.Monitor | None = None,
    ) -> None:
        super().__init__(ui, title, namespace, ui.clear_prompt, monitor)
        self.index = 0
        self.filling = False
        self.fields = box(True, 12, "fields")
        self.entry = self.search = search_entry(placeholder)
        self.entry.get_accessible().set_name(placeholder.removesuffix("…"))
        self.fields.add(self.entry)
        self.scroll = Results(ui.catalogue)
        self.fields.add(self.scroll)
        self.body.add(self.fields)
        self.details = box(spacing=12)
        self.body.add(self.details)
        footer = self.footer = box(spacing=12, style="actions")
        self.bindings = hints
        self.hints = KeyHints(*hints, clip=True)
        footer.pack_start(self.hints, True, True, 0)
        footer.add(KeyHints(("Esc", "Close")))
        self.position = optical_label("", "position")
        self.header.add(self.position)
        self.body.add(footer)
        self.window.connect_after("set-focus", lambda *_: self.update_hints())

    def search_hints(self) -> Rows:
        focus = self.window.get_focus()
        if focus == self.close:
            return (("Enter", "Close"), ("Tab", "Search"))
        if isinstance(focus, Gtk.Button):
            return (("Enter", "Activate"), ("Tab", "Move"))
        return self.bindings if self.position.get_text() else (("Tab", "Move"),)

    def update_hints(self) -> None:
        self.hints.set_hints(*self.search_hints())

    def defer_rows(self, append_batch: Callable[[], bool]) -> None:
        """Schedule one batch per frame, always reading the latest matches."""
        if self.filling:
            return
        self.filling = True
        # GTK runs tick callbacks before painting. Give the initial batch
        # its own first frame, even if a long menu is ready to append.
        opening = not self.window.get_mapped()

        def tick(_: Gtk.Widget, clock: Gdk.FrameClock) -> bool:
            nonlocal opening
            if opening:
                opening = False
                return True
            more = False
            try:
                more = not self.closing and append_batch()
                return more
            finally:
                self.filling = more

        # The window owns the callback. Its viewport can detach a list on
        # close without destroying it, leaving a list-owned tick alive.
        self.window.add_tick_callback(tick)

    def set_position(self, index: int, count: int) -> None:
        self.index = index
        self.position.set_text(position_text(index, count))
        self.update_hints()
