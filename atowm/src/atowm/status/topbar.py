"""One status strip per output, sharing the same system monitors."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from math import tau

import cairo
from atowm_common.colors import rgb

from atowm import integrations
from atowm.model import Catalogue
from atowm.session import outputs
from atowm.status.battery import Battery, BatteryIndicator
from atowm.status.capture import Source
from atowm.status.device import Failed, Reading, Unavailable
from atowm.status.indicators import CaptureControl, Lamp
from atowm.status.item import StatusButton, StatusItem
from atowm.status.network import Link
from atowm.status.state import SystemState
from atowm.theme import BAR_HEIGHT, chrome
from atowm.ui import glyphs
from atowm.ui.bindings import Gdk, GLib, GObject, Gtk, Layer
from atowm.ui.widgets import box, label, set_class


@dataclass(frozen=True, kw_only=True)
class BarOptions:
    clock_enabled: bool = True
    show_clock_date: bool = False
    battery_enabled: bool = True
    show_battery_percentage: bool = False

    @classmethod
    def from_settings(cls, settings: dict[str, dict[str, bool]]) -> BarOptions:
        clock = settings.get("clock", {})
        battery = settings.get("battery", {})
        return cls(
            clock_enabled=clock.get("enable", True),
            show_clock_date=clock.get("showDate", False),
            battery_enabled=battery.get("enable", True),
            show_battery_percentage=battery.get("showPercentage", False),
        )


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
        elif interface and link.label not in ("Offline", "Ethernet", interface):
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
    def __init__(
        self,
        catalogue: Catalogue,
        monitor: Gdk.Monitor,
        items: dict[str, StatusItem],
        controls: dict[Source, CaptureControl],
        *,
        options: BarOptions,
    ) -> None:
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
        bar.connect("draw", chrome.topbar)
        win.add(bar)
        self.network = Network()
        bar.pack_start(self.network, True, True, 0)
        self.items = {name: StatusButton(item) for name, item in items.items()}
        self.controls = Gtk.Button()
        self.controls.set_name("controlsButton")
        self.controls.set_can_focus(False)
        self.controls.set_tooltip_text("System controls  ·  Super+C")
        self.controls.get_accessible().set_name("System controls")
        self.controls.add(glyphs.Icon(glyphs.SLIDERS))
        self.inbox = Gtk.Button()
        self.inbox.set_name("inboxButton")
        self.inbox.set_can_focus(False)
        self.bell = glyphs.Icon(glyphs.BELL)
        self.bell.connect_after("draw", self.draw_badge)
        self.inbox.add(self.bell)
        indicators = box(style="indicators")
        self.lamps = {source: Lamp(source, catalogue, controls.get(source)) for source in Source}
        for lamp in self.lamps.values():
            indicators.add(lamp.button or lamp)
        self.battery = (
            BatteryIndicator(options.show_battery_percentage) if options.battery_enabled else None
        )
        self.clock = label("", "clock") if options.clock_enabled else None
        self.clock_format = "%H:%M"
        if self.clock is not None and options.show_clock_date:
            self.clock_format = "%d %b  %H:%M"
            self.clock.get_style_context().add_class("withDate")

        # The expanding network area separates the two ends of the bar.
        # On the right, each provider is a section and the capture icons share one.
        sections = (
            *self.items.values(),
            self.inbox,
            self.controls,
            indicators,
            self.battery,
            self.clock,
        )
        for index, section in enumerate(s for s in sections if s is not None):
            if index:
                divider = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL)
                # A hidden section takes its leading divider with it.
                divider.set_no_show_all(True)
                section.bind_property("visible", divider, "visible", GObject.BindingFlags.SYNC_CREATE)
                bar.add(divider)
            bar.add(section)

    def set_battery(self, reading: Reading[Battery]) -> None:
        if self.battery is None:
            return
        self.battery.display(None if isinstance(reading, Unavailable) else reading.value)
        # Keep a laptop-only icon off desktops while making service failures
        # discoverable even when no battery reading can be displayed.
        issue = f"\nBattery · {reading.message}" if isinstance(reading, Failed) else ""
        self.controls.set_tooltip_text("System controls  ·  Super+C" + issue)
        self.controls.get_accessible().set_description(issue.strip())

    def unread(self, count: int, quiet: bool) -> None:
        if bool(count) != bool(self.count) or self.quiet != quiet:
            set_class(self.bell, "unread", bool(count))
            self.bell.queue_draw()
        self.count, self.quiet = count, quiet
        tip = f"Notifications  ·  {count} unread  ·  Super+I"
        if quiet:
            tip += "  ·  Do Not Disturb"
        self.inbox.set_tooltip_text(tip)
        self.inbox.get_accessible().set_name(tip)

    def draw_badge(self, widget: Gtk.DrawingArea, cr: cairo.Context) -> None:
        cr.translate(widget.get_allocated_width() / 2, widget.get_allocated_height() / 2)
        if self.quiet:
            Gdk.cairo_set_source_rgba(cr, widget.get_style_context().get_color(widget.get_state_flags()))
            glyphs.draw_status_slash(cr)
        if self.count:
            cr.set_source_rgb(*rgb("primaryShade"))
            cr.arc(5, -5, 4.2, 0, tau)
            cr.fill()
            cr.set_source_rgb(*rgb("primaryHighlight"))
            cr.arc(5, -5, 2.8, 0, tau)
            cr.fill()

    def set_time(self, now: time.struct_time) -> None:
        if self.clock is None:
            return
        stamp = time.strftime(self.clock_format, now)
        if self.clock.get_text() != stamp:
            self.clock.set_text(stamp)
            self.clock.set_tooltip_text(time.strftime("%A, %d %B %Y · %Z", now))

    def set_capture(
        self, sources: frozenset[Source] | None, extra: set[Source], recorder_issue: str
    ) -> None:
        for source, lamp in self.lamps.items():
            active = source in extra or (sources is not None and source in sources)
            issue = "PipeWire unavailable" if sources is None else ""
            if source == Source.SCREEN and recorder_issue:
                issue = recorder_issue
            lamp.update(active, issue)


class TopBars:
    def __init__(
        self,
        catalogue: Catalogue,
        system: SystemState,
        action: Callable[[str, Gdk.Monitor], None],
        status_items: list[str],
        *,
        options: BarOptions,
    ) -> None:
        self.options = options
        self.catalogue = catalogue
        self.system = system
        self.action = action
        self.views: dict[Gdk.Monitor, TopBar] = {}
        self.count = 0
        self.link: tuple[Link, str, str] | None = None
        self.recording = False
        self.recorder_issue = ""
        self.sources: frozenset[Source] | None = None
        self.items = integrations.load(status_items, self.items_changed)
        system.link.subscribe(self.link_ready)
        system.capture.subscribe(self.capture_changed)
        system.recorder.subscribe(self.scanned)
        if system.battery:
            system.battery.subscribe(self.battery_changed)
        for control in system.controls.values():
            control.subscribe(lambda _: self.refresh_indicators())
        self.timer = GLib.timeout_add_seconds(1, self.refresh_clocks)

    def sync(self, monitors: set[Gdk.Monitor]) -> None:
        # Retain surfaces across rearrangements. Sway adjusts their usable width
        # when the rail moves or collapses.
        for monitor in self.views.keys() - monitors:
            self.views.pop(monitor).window.destroy()
        for monitor in monitors - self.views.keys():
            bar = self.views[monitor] = TopBar(
                self.catalogue, monitor, self.items, self.system.controls, options=self.options
            )
            bar.inbox.connect("clicked", lambda _, target: self.action("inbox", target), monitor)
            bar.controls.connect("clicked", lambda _, target: self.action("controls", target), monitor)
            bar.unread(self.count, self.system.quiet)
            if bar.battery is not None and self.system.battery is not None:
                bar.battery.connect("clicked", lambda _, target: self.action("power", target), monitor)
                bar.set_battery(self.system.battery.current)
            bar.set_capture(self.sources, self.additional_sources(), self.recorder_issue)
            if self.link is not None:
                bar.network.display(*self.link)
            bar.window.show_all()
        # A hotplug can straddle a minute boundary between timer ticks.
        self.refresh_clocks()

    def unread(self, count: int) -> None:
        self.count = count
        for bar in self.views.values():
            bar.unread(count, self.system.quiet)

    def battery_changed(self, reading: Reading[Battery]) -> None:
        for bar in self.views.values():
            bar.set_battery(reading)

    def capture_changed(self, reading: Reading[frozenset[Source]]) -> None:
        self.sources = None if isinstance(reading, Unavailable) else reading.value
        self.refresh_indicators()

    def refresh_indicators(self) -> None:
        extra = self.additional_sources()
        for bar in self.views.values():
            bar.set_capture(self.sources, extra, self.recorder_issue)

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
        self.refresh_indicators()

    def refresh_clocks(self) -> bool:
        now = time.localtime()
        for bar in self.views.values():
            bar.set_time(now)

        return GLib.SOURCE_CONTINUE

    def link_ready(self, reading: Reading[tuple[Link, str, str]]) -> None:
        link = reading.value if not isinstance(reading, Unavailable) else (Link(reading.message), "", "")
        if link == self.link:
            return
        self.link = link
        for bar in self.views.values():
            bar.network.display(*self.link)

    def scanned(self, reading: Reading[bool]) -> None:
        recording = not isinstance(reading, Unavailable) and reading.value
        self.recording = recording
        self.recorder_issue = reading.message if isinstance(reading, Unavailable) else ""
        self.refresh_indicators()

    def stop(self) -> None:
        GLib.source_remove(self.timer)
        for item in self.items.values():
            item.stop()
        self.sync(set())
