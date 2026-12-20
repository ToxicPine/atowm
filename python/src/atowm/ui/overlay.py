"""Shared layer-shell frame, keyboard capture and reversible entrance."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import cairo

from atowm.session import outputs
from atowm.ui.bindings import Gdk, Gtk, Layer
from atowm.ui.motion import Transition, ease_in, enabled, phase
from atowm.ui.widgets import box, button, optical_label

if TYPE_CHECKING:
    from atowm.session.shell import Shell


class Overlay:
    def __init__(
        self,
        ui: Shell,
        title: str,
        namespace: str,
        width: int,
        on_close: Callable[[], None],
        monitor: Gdk.Monitor | None = None,
        *,
        title_button: Gtk.Button | None = None,
    ) -> None:
        self.ui = ui
        self.on_close = on_close
        self.busy = self.closing = False
        self.top_inset = self.bottom_inset = 0
        win = self.window = Gtk.Window(title=title, modal=True, decorated=False)
        win.set_visual(win.get_screen().get_rgba_visual())
        win.set_name("overlay")
        Layer.init_for_window(win)
        Layer.set_namespace(win, namespace)
        outputs.place(win, monitor or outputs.focused(win.get_display()))
        Layer.set_layer(win, Layer.Layer.OVERLAY)
        Layer.set_keyboard_mode(win, Layer.KeyboardMode.EXCLUSIVE)
        Layer.set_exclusive_zone(win, -1)
        for edge in (Layer.Edge.LEFT, Layer.Edge.RIGHT, Layer.Edge.TOP, Layer.Edge.BOTTOM):
            Layer.set_anchor(win, edge, True)
        win.connect("key-press-event", self.key)
        win.connect("delete-event", lambda *_: self.dismiss() or True)
        win.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        win.connect("button-press-event", self.outside)
        outer = self.outer = box(True)
        win.add(outer)
        frame = self.body = box(True, style="workspace")
        frame.set_size_request(width, -1)
        frame.set_halign(Gtk.Align.CENTER)
        frame.set_valign(Gtk.Align.CENTER)
        outer.pack_start(frame, True, True, 0)

        header = box(spacing=10, style="workspaceTitle")
        self.caption = box(spacing=10)
        self.heading = optical_label(title.upper(), "heading")
        self.chevron = optical_label("»", "chevron")
        self.caption.add(self.chevron)
        self.caption.add(self.heading)
        if title_button is not None:
            title_button.add(self.caption)
        header.pack_start(title_button or self.caption, True, True, 0)
        self.close = button("×", self.dismiss, "Close  ·  Esc", "dismiss")
        self.close.get_accessible().set_name(f"Close {title}")
        header.add(self.close)
        frame.add(header)
        self.edge = Gtk.DrawingArea()
        self.edge.set_size_request(-1, 2)
        self.edge.connect("draw", self.draw_edge)
        frame.add(self.edge)
        self.transition = Transition(win, self.pose)
        self.pose(0)

    def show(self, focus: Gtk.Widget) -> None:
        self.window.show_all()
        focus.grab_focus()
        self.transition.play(1, 210 if enabled(self.ui.catalogue) else 0)

    def key(self, win: Gtk.Window, event: Gdk.EventKey) -> bool:
        if event.keyval == Gdk.KEY_Escape:
            self.dismiss()
            return True
        return False

    def draw_edge(self, widget: Gtk.DrawingArea, cr: cairo.Context) -> None:
        # One pass along the title bar, on the same clock as the modal.
        width = widget.get_allocated_width()
        end = width * self.transition.value
        cr.set_source_rgb(0.22, 0.035, 0.07)
        cr.paint()
        cr.set_source_rgb(0.40, 0.78, 0.81)
        cr.rectangle(0, 0, end, 1)
        cr.fill()
        if end < width:
            cr.set_source_rgb(0.85, 1, 1)
            cr.rectangle(end - 24, 0, 24, 2)
            cr.fill()

    def pose(self, progress: float) -> None:
        # Dim the desktop before the form resolves. Keep its final hit targets
        # stationary for the last third of the entrance.
        self.outer.set_opacity(phase(progress, 0, 0.66))
        self.body.set_opacity(phase(progress, 0.08, 0.88))
        self.edge.queue_draw()
        lift = round(8 * (1 - phase(progress, 0.04, 0.92)))
        self.body.set_margin_top(10 + lift + self.top_inset)
        self.body.set_margin_bottom(10 - lift + self.bottom_inset)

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

        self.transition.play(0, 135 if enabled(self.ui.catalogue) else 0, finish, curve=ease_in)


class SearchOverlay(Overlay):
    """Anchor the query as the results shrink. Arrows wrap, page keys stop at the ends."""

    def show_search(self, entry: Gtk.Entry, results: Gtk.Widget) -> None:
        self.show(entry)
        self.results = results
        self.initial_height = results.get_preferred_height()[1]
        entry.connect("changed", self.anchor_search)

    def anchor_search(self, *_: object) -> None:
        self.bottom_inset = max(0, self.initial_height - self.results.get_preferred_height()[1])
        self.pose(self.transition.value)

    @staticmethod
    def navigation(key: int, index: int, count: int) -> int | None:
        step = {Gdk.KEY_Down: 1, Gdk.KEY_Up: -1, Gdk.KEY_Page_Down: 5, Gdk.KEY_Page_Up: -5}.get(key)
        if step is None:
            return None
        if abs(step) > 1:
            return max(0, min(count - 1, index + step))
        return (index + step) % count if count else 0
