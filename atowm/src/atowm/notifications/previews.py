"""A keyboard-transparent, scrollable overlay on the focused output."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from math import ceil

import cairo
from atowm_common.colors import rgb

from atowm.model import Catalogue
from atowm.notifications.feed import Feed, Notice
from atowm.notifications.widgets import NoticeHeader, one_line
from atowm.reading import Observable
from atowm.session import outputs
from atowm.theme import BAR_HEIGHT, NOTICE, corner_shade
from atowm.ui.bindings import Gdk, GLib, Gtk, Layer
from atowm.ui.motion import EXIT, RESIZE, Transition, ease_in, enabled, phase
from atowm.ui.widgets import Wheel, box, label, set_class

WIDTH, HEIGHT = NOTICE.width, NOTICE.height
LEFT, TOP = NOTICE.shadow_left, NOTICE.top
STEP = HEIGHT + NOTICE.gap
DEPTH = 24
SHEET_HEIGHTS = (10, 7, 5)
# Bound Pango shaping on rapid replacements. The inbox retains the original message.
PREVIEW_CHARS = 256


@dataclass(frozen=True)
class Preview:
    id: int
    source: str
    title: str
    body: str
    urgent: bool


@dataclass(frozen=True)
class Page:
    origin: tuple[int, int] | None = None
    previews: tuple[Preview, ...] = ()


@cache
def _sheet(index: int, hovered: bool) -> cairo.LinearGradient:
    """Six reusable bevels. Paired stops preserve the one-pixel bands at any scale."""
    height = SHEET_HEIGHTS[index]
    light = (1.18 if hovered else 1.0) * (1 - 0.20 * index)
    base, rim = rgb("surface"), rgb("surfaceTinted")
    gradient = cairo.LinearGradient(0, 0, 0, -height)
    for dy in range(height + 1):
        k = light * (1 - min(0.78, dy / height))
        color = tuple(a + (b - a) * k for a, b in zip(base, rim, strict=True))
        if dy == 0:
            color = tuple(channel * light for channel in rgb("borderEmphasis"))
        gradient.add_color_stop_rgb(dy / height, *color)
        if dy < height:
            gradient.add_color_stop_rgb((dy + 1) / height, *color)
    return gradient


class Layers(Gtk.Button):
    """The exposed ends of up to three cards, painted back to front."""

    def __init__(self, stack: Previews, step: int) -> None:
        super().__init__()
        self.stack = stack
        self.above = step < 0
        self.goal = 0
        self.get_style_context().add_class("stackEdge")
        self.set_can_focus(False)
        self.get_accessible().set_name("Earlier notifications" if self.above else "Later notifications")
        self.connect("clicked", lambda _: stack.shift(step))
        self.connect("button-press-event", stack.press)
        self.sheet = Gtk.DrawingArea()
        self.sheet.set_size_request(WIDTH, DEPTH)
        self.sheet.connect("draw", self.draw_layers)
        self.add(self.sheet)
        self.sheet.show()
        self.animation = Transition(self, lambda _: self.sheet.queue_draw())
        stack.canvas.put(self, LEFT, 0)

    def arrange(self, count: int, y: int) -> None:
        self.stack.canvas.move(self, LEFT, y)
        goal = min(3, count)
        if goal == self.goal:
            return
        self.goal = goal
        if goal:
            self.show()
        self.animation.play(
            goal, RESIZE if enabled(self.stack.catalogue) else 0, None if goal else self.hide
        )

    def draw_layers(self, _: Gtk.DrawingArea, cr: cairo.Context) -> None:
        if self.above:
            cr.translate(0, DEPTH)
            cr.scale(1, -1)
        hovered = bool(self.get_state_flags() & Gtk.StateFlags.PRELIGHT)
        for index in reversed(range(ceil(self.animation.value))):
            # Each successive sheet recedes a little further into the shadow.
            fraction = min(1.0, self.animation.value - index)
            height = SHEET_HEIGHTS[index]
            edge = round((0, 10, 17)[index] + height * fraction)
            inset = (9, 18, 28)[index]
            width = WIDTH - 2 * inset
            cr.set_source_rgba(*rgb("shadow"), 0.7)
            cr.rectangle(inset - 1, 0, width + 2, edge + 2)
            cr.fill()
            cr.save()
            cr.translate(0, edge)
            cr.set_source(_sheet(index, hovered))
            cr.rectangle(inset, -edge, width, edge)
            cr.fill()
            cr.restore()


class Card:
    """Placement, visibility and typing can change independently during a burst."""

    def __init__(self, stack: Previews, item: Notice, y: int, *, unfolding: bool) -> None:
        self.stack = stack
        self.target = y
        self.widget = Gtk.Button()
        self.widget.set_can_focus(False)
        self.widget.set_size_request(WIDTH, HEIGHT)
        self.widget.get_style_context().add_class("notice")
        self.widget.connect("clicked", lambda _: stack.open_item(item.id))
        self.widget.connect("button-press-event", stack.press)
        layout = Gtk.Overlay()
        content = box(True, 3, "noticeText")
        content.set_valign(Gtk.Align.CENTER)
        self.header = NoticeHeader(preview=True)
        content.add(self.header)
        self.title = label("", "subject", 1)
        self.detail = label("", "message", 1)
        for line in (self.title, self.detail):
            line.set_has_tooltip(False)
            content.add(line)
        layout.add(content)
        self.meter = Gtk.ProgressBar(orientation=Gtk.Orientation.VERTICAL, inverted=True)
        self.meter.set_halign(Gtk.Align.START)
        self.meter.set_margin_start(5)
        self.meter.set_margin_top(7)
        self.meter.set_margin_bottom(7)
        layout.add_overlay(self.meter)
        layout.set_overlay_pass_through(self.meter, True)
        self.widget.add(layout)
        self.detail.set_no_show_all(True)
        self.meter.set_no_show_all(True)
        self.slide = 0 if unfolding else NOTICE.slide
        self.position = Transition(self.widget, self.place, initial=y)
        self.visibility = Transition(self.widget, self.reveal)
        self.typing = Transition(self.widget, self.write)
        self.letters = -1
        self.x = LEFT + self.slide
        self.y = y
        stack.canvas.put(self.widget, self.x, y)
        self.reveal(0)
        fresh = item.remaining == item.duration
        self.update(item, type_title=fresh and not unfolding and enabled(stack.catalogue))
        self.widget.show_all()

    def update(self, item: Notice, *, type_title: bool = False) -> None:
        self.item = item
        set_class(self.widget, "urgent", item.urgent)
        self.widget.get_accessible().set_name(f"{item.source} · {item.title}")
        self.header.update(item)
        title = one_line(item.title)[:PREVIEW_CHARS]
        body = one_line(item.body)[:PREVIEW_CHARS]
        self.preview = Preview(item.id, one_line(item.source)[:PREVIEW_CHARS], title, body, item.urgent)
        self.text = title or body
        self.detail.set_text(body if title else "")
        self.detail.set_visible(bool(title and body))
        self.meter.set_visible(bool(item.duration) and enabled(self.stack.catalogue))
        self.progress()
        self.letters = -1
        if type_title:
            self.write(0)
            self.typing.play(1, NOTICE.typing_ms, curve=lambda t: t)
        else:
            # Replacements often carry live progress. Show the new value immediately.
            self.typing.play(1, 0)

    def progress(self) -> float:
        """Return seconds until the next rib drains, or expiry with reduced motion."""
        remaining = self.item.remaining
        if not self.meter.get_visible():
            return remaining
        steps = NOTICE.gauge_steps
        lit = ceil(steps * (remaining / self.item.duration))
        fraction = lit / steps
        if self.meter.get_fraction() != fraction:
            self.meter.set_fraction(fraction)
        return remaining - self.item.duration * (lit - 1) / steps

    def write(self, t: float) -> None:
        # Stop typing at the visible line, even for very long messages.
        count = round(min(NOTICE.typing_limit, len(self.text)) * phase(t, 0.1, 0.78))
        if t >= 0.78:
            count = len(self.text)
        if count != self.letters:
            self.letters = count
            self.title.set_text(self.text if count == len(self.text) else self.text[:count] + "▏")
        self.detail.set_opacity(phase(t, 0.54, 1))

    def place(self, y: float) -> None:
        x = LEFT + round(self.slide * (1 - self.visibility.value))
        if (x, round(y)) != (self.x, self.y):
            self.x, self.y = x, round(y)
            self.stack.canvas.move(self.widget, self.x, self.y)

    def reveal(self, opacity: float) -> None:
        self.widget.set_opacity(opacity)
        self.place(self.position.value)

    def move(self, target: int) -> None:
        if self.target != target:
            self.target = target
            self.position.play(target, RESIZE if enabled(self.stack.catalogue) else 0)

    def show(self, *, resume: bool = False) -> None:
        self.widget.set_sensitive(True)
        animate = not resume and enabled(self.stack.catalogue)
        self.visibility.play(1, NOTICE.reveal_ms if animate else 0)

    def retire(self, direction: int) -> None:
        self.widget.set_sensitive(False)
        self.typing.stop()
        if direction:
            self.move(self.y + direction * NOTICE.slide)

        def finish() -> None:
            del self.stack.retiring[self.item.id]
            self.widget.destroy()

        self.visibility.play(0, EXIT if enabled(self.stack.catalogue) else 0, finish, curve=ease_in)


class Previews:
    def __init__(
        self,
        catalogue: Catalogue,
        feed: Feed,
        open_item: Callable[[int], None],
        focused: Callable[[], Gdk.Monitor | None],
    ) -> None:
        self.displayed = Observable(Page())
        self.focused = focused
        self.catalogue, self.feed, self.open_item = catalogue, feed, open_item
        self.cards: dict[int, Card] = {}
        self.retiring: dict[int, Card] = {}
        self.wheel = Wheel()
        self.timer = 0
        self.last = 0.0
        self.overlays: list[Gtk.Window] = []
        self.resume_source = 0
        self.deferred_error = 0
        win = self.window = Gtk.Window(decorated=False)
        win.set_visual(win.get_screen().get_rgba_visual())
        win.set_name("previews")
        Layer.init_for_window(win)
        Layer.set_namespace(win, "atowm-notifications")
        Layer.set_layer(win, Layer.Layer.OVERLAY)
        Layer.set_keyboard_mode(win, Layer.KeyboardMode.NONE)
        Layer.set_exclusive_zone(win, 0)
        Layer.set_anchor(win, Layer.Edge.TOP, True)
        Layer.set_anchor(win, Layer.Edge.RIGHT, True)
        win.add_events(
            Gdk.EventMask.SCROLL_MASK
            | Gdk.EventMask.SMOOTH_SCROLL_MASK
            | Gdk.EventMask.ENTER_NOTIFY_MASK
            | Gdk.EventMask.LEAVE_NOTIFY_MASK
        )
        win.connect("scroll-event", self.scroll)
        win.connect("enter-notify-event", self.hover, True)
        win.connect("leave-notify-event", self.hover, False)
        self.canvas = Gtk.Fixed()
        self.canvas.connect("draw", self.vignette)
        win.add(self.canvas)
        self.upper = Layers(self, -1)
        self.lower = Layers(self, 1)
        # Fade the shadow independently. The cards already own their opacity.
        self.fade = Transition(win, lambda _: self.canvas.queue_draw())
        self.canvas.show()

    def vignette(self, widget: Gtk.Fixed, cr: cairo.Context) -> bool:
        width = widget.get_allocated_width()
        height = max(1, widget.get_allocated_height())
        cr.save()
        cr.scale(width, height)
        corner_shade(cr, strength=self.fade.value)
        cr.restore()
        return False

    def hover(self, _: Gtk.Window, event: Gdk.EventCrossing, inside: bool) -> bool:
        if event.detail != Gdk.NotifyType.INFERIOR:
            if inside:
                if self.pause_timer():
                    self.render()
            else:
                self.start_timer()
        return False

    def start_timer(self) -> None:
        if self.cards and not self.timer:
            delay = min(card.progress() for card in self.cards.values())
            self.last = time.monotonic()
            self.timer = GLib.timeout_add(max(1, ceil(delay * 1000)), self.tick)

    def pause_timer(self) -> bool:
        if not self.timer:
            return False
        GLib.source_remove(self.timer)
        return self.settle_timer()

    def settle_timer(self) -> bool:
        self.timer = 0
        return self.feed.tick(time.monotonic() - self.last, (c.item for c in self.cards.values()))

    def press(self, _: Gtk.Button, event: Gdk.EventButton) -> bool:
        if event.button == 3:
            self.hide()
            return True
        return False

    def scroll(self, _: Gtk.Window, event: Gdk.EventScroll) -> bool:
        if step := self.wheel.step(event):
            self.shift(step)
        return True

    def shift(self, step: int) -> None:
        if self.feed.paused:
            return
        before = self.feed.offset
        self.feed.scroll(step)
        if self.feed.offset != before:
            self.render(self.feed.offset - before)

    def cover(self, window: Gtk.Window) -> None:
        """Keep the queue intact through the entire lifetime of a modal surface."""
        self.overlays.append(window)
        window.connect("destroy", self.uncover)
        self.feed.paused = True
        self.feed.feedback = 0
        self.unmap()

    def prioritize(self, ident: int, dialog: Gtk.Window | None) -> None:
        if self.overlays and self.overlays[-1] is dialog:
            self.feed.feedback = ident
        elif self.feed.paused:
            # A background operation can fail while another dialog owns the
            # screen. Bring the latest error into view when the stack resumes.
            self.deferred_error = ident
        elif ident not in self.feed.visible:
            self.feed.scroll(self.feed.queue.index(ident) - self.feed.offset)

    def uncover(self, window: Gtk.Window) -> None:
        self.overlays.remove(window)
        if not self.overlays and not self.resume_source:
            # A dismissal callback can open another dialog or focus a different
            # workspace. Wait for it before mapping on the focused output.
            self.resume_source = GLib.idle_add(self.resume)

    def resume(self) -> None:
        self.resume_source = 0
        if not self.overlays:
            self.feed.paused = False
            self.feed.feedback = 0
            if self.deferred_error in self.feed.queue:
                self.prioritize(self.deferred_error, None)
            self.deferred_error = 0
            self.render()

    def unmap(self) -> None:
        # No fade over the incoming modal. The feed owns the remaining time,
        # independent of any widgets and frame callbacks on this output.
        if not self.window.get_visible():
            return
        self.pause_timer()
        self.fade.play(0, 0)
        for card in self.cards.values():
            card.widget.destroy()
        self.cards.clear()
        self.finish_hide()

    def hide(self) -> None:
        if not self.feed.queue:
            return
        for ident in self.feed.queue.copy():
            if self.feed.history[ident].transient:
                self.feed.remove(ident, 1)
        self.feed.queue.clear()
        self.feed.offset = 0
        self.render()

    def finish_hide(self) -> None:
        # Unmapping stops frame clocks, including any unfinished child transitions.
        for card in self.retiring.values():
            card.widget.destroy()
        self.retiring.clear()
        for edge in (self.upper, self.lower):
            if edge.goal or edge.animation.tick is not None:
                edge.goal = 0
                edge.animation.play(0, 0, edge.hide)
        self.window.hide()
        self.displayed.publish(Page())

    def render(self, shift: int = 0) -> None:
        feed = self.feed
        showing = bool(self.cards)
        # Settle the old page before swapping cards. An existing stack
        # without a timer is hovered and must stay paused through updates.
        running = bool(self.timer) or not showing
        self.pause_timer()
        if feed.visible:
            monitor = Layer.get_monitor(self.window) if showing else self.focused()
            outputs.place(self.window, monitor)
            height = monitor.get_geometry().height if monitor else 720
            # Clip only the shadow on short outputs. Keep every visible card clickable.
            self.max_height = height - BAR_HEIGHT
            available = self.max_height - TOP - DEPTH
            feed.capacity = max(1, min(feed.policy.visible, (available + NOTICE.gap) // STEP))
            feed.scroll(0)
            if not showing:
                self.wheel = Wheel()
                self.window.show()
                self.fade.play(1, NOTICE.reveal_ms if enabled(self.catalogue) else 0)
        current = feed.visible
        # Trackpads can advance several notices in one event. Keep the
        # entrance and exit offsets independent of the number skipped.
        direction = max(-1, min(1, shift))
        for ident, old in list(self.cards.items()):
            if ident not in current:
                self.retiring[ident] = self.cards.pop(ident)
                old.retire(-direction)
        if not current:
            self.displayed.publish(Page())
            if showing:
                self.upper.arrange(0, TOP - DEPTH)
                self.lower.arrange(0, TOP + HEIGHT)
                self.window.input_shape_combine_region(cairo.Region())
                self.fade.play(
                    0, RESIZE if enabled(self.catalogue) else 0, self.finish_hide, curve=ease_in
                )
            return
        bottom = TOP + STEP * len(current) - NOTICE.gap
        self.canvas.set_size_request(
            LEFT + WIDTH + NOTICE.right, min(self.max_height, bottom + NOTICE.shadow_bottom)
        )
        self.upper.arrange(0 if feed.paused else feed.offset, TOP - DEPTH)
        self.lower.arrange(feed.below, bottom)
        for index, ident in enumerate(current):
            y = TOP + STEP * index
            item = feed.history[ident]
            card = self.cards.get(ident)
            if card is None:
                card = self.retiring.pop(ident, None)
                if card is None:
                    start_y = y + NOTICE.slide * direction
                    card = Card(self, item, start_y, unfolding=bool(shift))
                else:
                    card.update(item)
                self.cards[ident] = card
                card.show(resume=not showing and item.remaining < item.duration)
            elif card.item is not item:
                card.update(item)
            card.move(y)
        if running:
            self.start_timer()
        # Leave the gaps between cards transparent to clicks.
        region = cairo.Region()
        for index in range(len(current)):
            region.union(cairo.RectangleInt(LEFT, TOP + STEP * index, WIDTH, HEIGHT))
        for edge, boundary in ((self.upper, TOP), (self.lower, bottom)):
            if edge.goal:
                height = (0, 12, 19, 24)[edge.goal]
                y = boundary - height if edge.above else boundary
                region.union(cairo.RectangleInt(LEFT + 9, y, WIDTH - 18, height))
        self.window.input_shape_combine_region(region)
        # The visible page excludes queued, suppressed and retiring cards.
        target = Layer.get_monitor(self.window)
        rect = target.get_geometry() if target else None
        origin = (rect.x, rect.y) if rect else None
        self.displayed.publish(Page(origin, tuple(self.cards[i].preview for i in current)))

    def tick(self) -> bool:
        if self.settle_timer():
            self.render()
        self.start_timer()
        return GLib.SOURCE_REMOVE

    def stop(self) -> None:
        if self.resume_source:
            GLib.source_remove(self.resume_source)
        self.pause_timer()
        self.window.destroy()
