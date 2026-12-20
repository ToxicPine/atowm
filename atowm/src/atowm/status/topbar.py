"""One status strip per output, sharing the same system monitors."""

from __future__ import annotations

import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from math import pi, tau

import cairo
from atowm_common.colors import rgb

from atowm import integrations
from atowm.model import Catalogue
from atowm.session import outputs
from atowm.status.capture import PipeWire, Source, direct_recorder
from atowm.status.item import StatusButton, StatusItem
from atowm.status.network import Link, connection
from atowm.theme import BAR_HEIGHT
from atowm.ui.bindings import Gdk, GLib, Gtk, Layer
from atowm.ui.motion import Transition, enabled
from atowm.ui.widgets import box, label

INDICATORS = {
    Source.SCREEN: rgb("signalDanger"),
    Source.MIC: rgb("signalWarning"),
    Source.CAMERA: rgb("signalSuccess"),
}


class Lamp(Gtk.DrawingArea):
    def __init__(self, source: Source, catalogue: Catalogue) -> None:
        super().__init__()
        self.source = source
        self.catalogue = catalogue
        self.active = False
        self.set_size_request(30, 26)
        self.transition = Transition(self, lambda _: self.queue_draw())
        self.connect("draw", self.draw_icon)
        self.update(False, False)

    def update(self, active: bool, available: bool) -> None:
        status = "Active" if active else "Inactive" if available else "PipeWire unavailable"
        description = f"{self.source} · {status}"
        if self.get_tooltip_text() != description:
            self.set_tooltip_text(description)
            self.get_accessible().set_name(description)
        if active != self.active:
            self.active = active
            self.transition.play(float(active), 150 if enabled(self.catalogue) else 0)

    def draw_icon(self, widget: Gtk.DrawingArea, cr: cairo.Context) -> None:
        cr.translate(widget.get_allocated_width() // 2, widget.get_allocated_height() // 2)
        cr.set_line_join(cairo.LineJoin.ROUND)
        cr.set_line_cap(cairo.LineCap.ROUND)
        if self.source == Source.SCREEN:
            cr.rectangle(-7.5, -5.5, 15, 10)
            cr.move_to(-3.5, 6.8)
            cr.rel_line_to(7, 0)
        elif self.source == Source.MIC:
            cr.arc(0, -4, 2.5, pi, tau)
            cr.arc(0, 0, 2.5, 0, pi)
            cr.close_path()
            cr.move_to(5.5, -1)
            cr.arc(0, 0, 5.5, 0, pi)
            cr.line_to(-5.5, -1)
            cr.move_to(0, 5.5)
            cr.line_to(0, 8)
        else:
            cr.rectangle(-7.5, -4.5, 10, 9)
            cr.move_to(3, -1.75)
            cr.line_to(7.5, -4)
            cr.line_to(7.5, 4)
            cr.line_to(3, 1.75)

        level = self.transition.value
        color = INDICATORS[self.source]
        if level:
            for width, opacity in ((9, 0.045), (5, 0.12), (3, 0.21)):
                cr.set_line_width(width)
                cr.set_source_rgba(*color, opacity * level)
                cr.stroke_preserve()
        cr.set_line_width(1.45)
        cr.set_source_rgb(*(a + (b - a) * level for a, b in zip(rgb("iconMuted"), color, strict=True)))
        cr.stroke()
        if self.source == Source.SCREEN:
            cr.arc(0, -0.5, 2.2, 0, tau)
            cr.fill()


class Network(Gtk.Box):
    def __init__(self) -> None:
        super().__init__(spacing=7)
        self.name = label("", "linkName", 26)
        self.signal = Gtk.DrawingArea()
        self.signal.set_size_request(17, 12)
        self.signal.set_valign(Gtk.Align.CENTER)
        self.signal.set_no_show_all(True)
        self.signal.connect("draw", self.draw_signal)
        self.add(self.signal)
        self.add(self.name)
        self.bars = 0

    def draw_signal(self, _: Gtk.DrawingArea, cr: cairo.Context) -> None:
        for i, height in enumerate((3, 6, 9, 12)):
            cr.set_source_rgba(*rgb("signalInfo"), 1 if i < self.bars else 0.21)
            cr.rectangle(i * 5, 12 - height, 2, height)
            cr.fill()

    def display(self, link: Link, interface: str, address: str) -> None:
        tip = f"{interface} · {address}" if interface else link.label
        description = link.label
        if link.strength is not None:
            description += f" · {link.strength}%"
            tip = f"{description}\n{tip}"
        elif link.label not in ("Offline", "Ethernet", interface):
            tip = f"{link.label}\n{tip}"
        self.name.set_text(link.label)
        self.name.get_accessible().set_name(description)
        self.name.set_tooltip_text(tip)
        self.signal.set_tooltip_text(tip)
        self.signal.set_visible(link.strength is not None)
        if self.bars != link.bars:
            self.bars = link.bars
            self.signal.queue_draw()


class TopBar:
    def __init__(self, catalogue: Catalogue, monitor: Gdk.Monitor, items: dict[str, StatusItem]) -> None:
        self.count = 0
        self.quiet = False
        win = self.window = Gtk.Window(title="atowm status", decorated=False)
        Layer.init_for_window(win)
        Layer.set_namespace(win, "atowm-status")
        outputs.place(win, monitor)
        # Sway reserves TOP surfaces first, including the full-height rail.
        Layer.set_layer(win, Layer.Layer.BOTTOM)
        Layer.set_keyboard_mode(win, Layer.KeyboardMode.NONE)
        for edge in (Layer.Edge.LEFT, Layer.Edge.RIGHT, Layer.Edge.TOP):
            Layer.set_anchor(win, edge, True)
        Layer.auto_exclusive_zone_enable(win)
        bar = box(style="topbar")
        bar.set_size_request(-1, BAR_HEIGHT)
        win.add(bar)
        self.network = Network()
        bar.pack_start(self.network, True, True, 0)
        self.items = {name: StatusButton(item) for name, item in items.items()}
        for button in self.items.values():
            bar.add(button)
        self.controls = Gtk.Button()
        self.controls.set_name("controlsButton")
        self.controls.set_can_focus(False)
        self.controls.set_tooltip_text("System controls  ·  Super+C")
        self.controls.get_accessible().set_name("System controls")
        sliders = Gtk.DrawingArea()
        sliders.set_size_request(26, 24)
        sliders.connect("draw", self.draw_controls)
        self.controls.add(sliders)
        bar.add(self.controls)
        self.inbox = Gtk.Button()
        self.inbox.set_name("inboxButton")
        self.inbox.set_can_focus(False)
        self.inbox.set_margin_end(9)
        self.bell = Gtk.DrawingArea()
        self.bell.set_size_request(26, 24)
        self.bell.connect("draw", self.draw_bell)
        self.inbox.add(self.bell)
        bar.add(self.inbox)
        bar.add(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        indicators = box(style="indicators")
        self.lamps = {source: Lamp(source, catalogue) for source in Source}
        for lamp in self.lamps.values():
            indicators.add(lamp)
        bar.add(indicators)
        bar.add(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        self.clock = label("", "clock")
        bar.add(self.clock)

    def draw_controls(self, widget: Gtk.DrawingArea, cr: cairo.Context) -> None:
        cr.translate(widget.get_allocated_width() // 2, widget.get_allocated_height() // 2)
        cr.set_source_rgb(*rgb("textSecondary"))
        cr.set_line_width(1.5)
        cr.set_line_cap(cairo.LineCap.ROUND)
        for x, y in ((-3, -3.5), (3, 3.5)):
            cr.move_to(-7.5, y)
            cr.line_to(x - 2.5, y)
            cr.move_to(x + 2.5, y)
            cr.line_to(7.5, y)
            cr.new_sub_path()
            cr.arc(x, y, 2.3, 0, tau)
            cr.stroke()

    def unread(self, count: int, quiet: bool) -> None:
        self.count, self.quiet = count, quiet
        tip = f"Notifications  ·  {count} unread  ·  Super+I"
        if quiet:
            tip += "  ·  Do Not Disturb"
        self.inbox.set_tooltip_text(tip)
        self.inbox.get_accessible().set_name(tip)
        self.bell.queue_draw()

    def draw_bell(self, widget: Gtk.DrawingArea, cr: cairo.Context) -> None:
        cr.translate(widget.get_allocated_width() // 2, widget.get_allocated_height() // 2)
        cr.set_source_rgb(*rgb("textSecondary" if self.count else "iconMuted"))
        cr.set_line_width(1.4)
        cr.set_line_cap(cairo.LineCap.ROUND)
        cr.set_line_join(cairo.LineJoin.ROUND)
        cr.move_to(-6.5, 4)
        cr.line_to(-4.5, 0)
        cr.arc(0, -2, 4.5, pi, tau)
        cr.line_to(4.5, 0)
        cr.line_to(6.5, 4)
        cr.close_path()
        cr.stroke()
        cr.arc(0, 5.8, 1.6, 0.25, pi - 0.25)
        cr.stroke()
        if self.quiet:
            cr.set_line_width(2)
            cr.move_to(-7, -7)
            cr.line_to(7, 7)
            cr.stroke()
        if self.count:
            cr.set_source_rgb(*rgb("primaryShade"))
            cr.arc(5, -5, 4.2, 0, tau)
            cr.fill()
            cr.set_source_rgb(*rgb("primaryHighlight"))
            cr.arc(5, -5, 2.8, 0, tau)
            cr.fill()

    def set_time(self, now: time.struct_time) -> None:
        stamp = time.strftime("%H:%M", now)
        if self.clock.get_text() != stamp:
            self.clock.set_text(stamp)
            self.clock.set_tooltip_text(time.strftime("%A, %d %B %Y · %Z", now))

    def set_capture(self, sources: frozenset[Source] | None, extra: set[Source]) -> None:
        for source, lamp in self.lamps.items():
            active = source in extra or (sources is not None and source in sources)
            lamp.update(active, sources is not None)


class TopBars:
    def __init__(
        self,
        catalogue: Catalogue,
        pool: ThreadPoolExecutor,
        action: Callable[[str, Gdk.Monitor], None],
        status_items: list[str],
    ) -> None:
        self.catalogue = catalogue
        self.pool = pool
        self.action = action
        self.quiet = False
        self.views: dict[Gdk.Monitor, TopBar] = {}
        self.count = 0
        self.next_link = 0.0
        self.link: tuple[Link, str, str] | None = None
        self.scanning = False
        self.recording = False
        self.sources: frozenset[Source] | None = None
        self.items = integrations.load(status_items, self.items_changed)
        self.monitor = PipeWire(lambda sources: GLib.idle_add(self.changed, sources))
        self.refresh()
        self.timer = GLib.timeout_add(1000, self.refresh)

    def sync(self, monitors: set[Gdk.Monitor]) -> None:
        # Retain surfaces across rearrangements. Sway adjusts their usable width
        # when the rail moves or collapses.
        for monitor in self.views.keys() - monitors:
            self.views.pop(monitor).window.destroy()
        for monitor in monitors - self.views.keys():
            bar = self.views[monitor] = TopBar(self.catalogue, monitor, self.items)
            bar.inbox.connect("clicked", lambda _, target: self.action("inbox", target), monitor)
            bar.controls.connect("clicked", lambda _, target: self.action("controls", target), monitor)
            bar.unread(self.count, self.quiet)
            bar.set_time(time.localtime())
            bar.set_capture(self.sources, self.additional_sources())
            if self.link is not None:
                bar.network.display(*self.link)
            bar.window.show_all()

    def unread(self, count: int) -> None:
        self.count = count
        for bar in self.views.values():
            bar.unread(count, self.quiet)

    def changed(self, sources: frozenset[Source] | None) -> None:
        self.sources = sources
        extra = self.additional_sources()
        for bar in self.views.values():
            bar.set_capture(sources, extra)

    def additional_sources(self) -> set[Source]:
        sources = {Source.SCREEN} if self.recording else set[Source]()
        for item in self.items.values():
            sources.update(item.status.sources)
        return sources

    def items_changed(self) -> None:
        if not self.views:
            # Providers may publish during construction, before the first output.
            return
        for bar in self.views.values():
            for button in bar.items.values():
                button.refresh()
        self.changed(self.sources)

    def refresh(self) -> bool:
        now = time.localtime()
        for bar in self.views.values():
            bar.set_time(now)
        if time.monotonic() >= self.next_link:
            self.next_link = time.monotonic() + 5
            self.pool.submit(connection).add_done_callback(lambda f: GLib.idle_add(self.link_ready, f))
        if not self.scanning:
            self.scanning = True
            self.pool.submit(direct_recorder).add_done_callback(lambda f: GLib.idle_add(self.scanned, f))
        return GLib.SOURCE_CONTINUE

    def link_ready(self, result: Future[tuple[Link, str, str]]) -> None:
        self.link = result.result()
        for bar in self.views.values():
            bar.network.display(*self.link)

    def scanned(self, result: Future[bool]) -> None:
        self.scanning = False
        recording = result.result()
        if self.recording != recording:
            self.recording = recording
            self.changed(self.sources)

    def stop(self) -> None:
        GLib.source_remove(self.timer)
        self.monitor.stop()
        for item in self.items.values():
            item.stop()
        self.sync(set())
