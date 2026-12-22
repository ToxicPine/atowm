"""One status strip per output, sharing the same system monitors."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from math import ceil
from typing import Any

import cairo

from atowm.keybindings import DEFAULTS, Keybindings
from atowm.model import Catalogue
from atowm.notifications.feed import Feed
from atowm.reading import Failed, Reading, Unavailable
from atowm.session import outputs
from atowm.session.ssh import Connection as SSHConnection
from atowm.status.battery import Battery, BatteryIndicator
from atowm.status.capture import Source
from atowm.status.indicators import CaptureControl, Lamp
from atowm.status.item import StatusButton, StatusItem
from atowm.status.keyboard import KeyboardButton
from atowm.status.network import Connection, Link
from atowm.status.remote import Server
from atowm.status.state import SystemState
from atowm.theme import BAR_HEIGHT, chrome
from atowm.tray.bar import TrayArea
from atowm.ui import glyphs
from atowm.ui.bindings import Gdk, GLib, Gtk, Layer
from atowm.ui.widgets import box, label, set_class


@dataclass(frozen=True, kw_only=True)
class BarOptions:
    keyboard_enabled: bool = True
    clock_enabled: bool = True
    show_clock_date: bool = False
    battery_enabled: bool = True
    show_battery_percentage: bool = False
    tray_enabled: bool = True
    max_tray_icons: int | None = None

    def __post_init__(self) -> None:
        if self.max_tray_icons is not None and self.max_tray_icons < 0:
            raise ValueError("topBar.tray.maxIcons cannot be negative")

    @classmethod
    def from_settings(cls, settings: dict[str, dict[str, Any]]) -> BarOptions:
        clock = settings.get("clock", {})
        battery = settings.get("battery", {})
        tray = settings.get("tray", {})
        return cls(
            keyboard_enabled=settings.get("keyboard", {}).get("enable", True),
            clock_enabled=clock.get("enable", True),
            show_clock_date=clock.get("showDate", False),
            battery_enabled=battery.get("enable", True),
            show_battery_percentage=battery.get("showPercentage", False),
            tray_enabled=tray.get("enable", True),
            max_tray_icons=tray.get("maxIcons"),
        )


class Network(Gtk.Box):
    def __init__(self) -> None:
        super().__init__()
        self.compact = False
        self.name = label("", "linkName", 26)
        self.signal = glyphs.Icon(glyphs.SIGNAL[0])
        self.signal.get_style_context().add_class("signal")
        self.signal.set_no_show_all(True)
        self.add(self.signal)
        self.add(self.name)
        self.name.show()
        self.set_no_show_all(True)

    def update(self, reading: Reading[Connection]) -> None:
        if isinstance(reading, Failed):
            # The shell reports the error once. Clear the old name and signal
            # on every monitor without claiming the connection is offline.
            self.display(Link(""), "", "")
        elif isinstance(reading, Unavailable):
            self.display(Link(reading.message), "", "")
        else:
            self.display(*reading.value)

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
        self.signal.get_accessible().set_name(description)
        self.signal.set_tooltip_text(tip)
        self.signal.set_visible(link.strength is not None)
        self.signal.display(glyphs.SIGNAL[link.bars])
        self.refit(self.compact)
        self.set_visible(bool(link.label))

    def refit(self, compact: bool) -> None:
        self.compact = compact
        self.name.set_visible(not compact or not self.signal.get_visible())


class Bell(glyphs.Icon):
    def __init__(self) -> None:
        super().__init__(glyphs.BELL)
        self.unread = False
        self.quiet = False

    def update(self, unread: bool, quiet: bool) -> None:
        if self.unread == unread and self.quiet == quiet:
            return
        self.unread, self.quiet = unread, quiet
        set_class(self, "unread", unread)
        self.queue_draw()

    def render(self, cr: cairo.Context, bounds: glyphs.IconSize) -> None:
        with glyphs.marked(cr):
            super().render(cr, bounds)
            cr.translate(bounds.width / 2, bounds.height / 2)
            if self.quiet:
                glyphs.draw_status_slash(cr)
            if self.unread:
                glyphs.draw_status_dot(cr)


def add_sections(row: Gtk.Box, *sections: Gtk.Widget | None) -> None:
    """Show a divider only between visible sections on the same end of the bar."""
    pairs: list[tuple[Gtk.Separator | None, Gtk.Widget]] = []

    def update(*_: object) -> None:
        seen = False
        for divider, section in pairs:
            visible = section.get_visible()
            if divider is not None:
                divider.set_visible(seen and visible)
            seen |= visible

    for section in sections:
        if section is None:
            continue
        divider = None
        if pairs:
            divider = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL)
            divider.set_no_show_all(True)
            row.add(divider)
        row.add(section)
        pairs.append((divider, section))
        section.connect("notify::visible", update)
    update()


class TopBar:
    def __init__(
        self,
        catalogue: Catalogue,
        monitor: Gdk.Monitor,
        items: dict[str, StatusItem],
        controls: dict[Source, CaptureControl],
        *,
        options: BarOptions,
        keys: Keybindings = DEFAULTS,
    ) -> None:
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
        self.keys = keys
        self.options = options
        self.bar = bar = box(style="topbar")
        bar.set_size_request(-1, BAR_HEIGHT)
        bar.connect("draw", chrome.topbar)
        win.add(bar)
        self.network = Network()
        self.server = Server()
        links = box(style="links")
        add_sections(links, self.network, self.server)
        bar.pack_start(links, True, True, 0)
        self.items = {name: StatusButton(item) for name, item in items.items()}
        self.controls = Gtk.Button()
        self.controls.set_name("controlsButton")
        self.controls.set_can_focus(False)
        self.controls.set_tooltip_text(self.keys.hint("controls", "System controls"))
        self.controls.get_accessible().set_name("System controls")
        self.controls.add(glyphs.Icon(glyphs.SLIDERS))
        self.inbox = Gtk.Button()
        self.inbox.set_name("inboxButton")
        self.inbox.set_can_focus(False)
        self.bell = Bell()
        self.inbox.add(self.bell)
        indicators = box(style="indicators")
        self.lamps = {source: Lamp(source, catalogue, controls.get(source), keys) for source in Source}
        for lamp in self.lamps.values():
            indicators.add(lamp.button or lamp)
        self.keyboard = KeyboardButton(keys) if options.keyboard_enabled else None
        self.battery = (
            BatteryIndicator(options.show_battery_percentage, keys.hint("power", "Change power mode"))
            if options.battery_enabled
            else None
        )
        self.clock = label("", "clock") if options.clock_enabled else None
        self.tray = TrayArea(keys, options.max_tray_icons) if options.tray_enabled else None
        self.refit(monitor.get_geometry().width)

        # The expanding network area separates the two ends of the bar.
        # On the right, each provider is a section and the capture icons share one.
        # The tray comes first, so new applications never move the fixed controls.
        add_sections(
            bar,
            self.tray,
            *self.items.values(),
            self.inbox,
            self.controls,
            indicators,
            self.keyboard,
            self.battery,
            self.clock,
        )

    def refit(self, width: int) -> None:
        # Tighten gaps first, then drop the date and finally the percentage.
        # Both remain available in tooltips. Keep every control at full size.
        set_class(self.bar, "compact", width < 576)
        compact = width < 440
        self.network.refit(compact)
        if self.battery is not None:
            self.battery.percent.set_visible(self.options.show_battery_percentage and not compact)
        if self.clock is not None:
            date = self.options.show_clock_date and width >= 520
            set_class(self.clock, "withDate", date)
            self.clock_format = "%d %b  %H:%M" if date else "%H:%M"
            self.set_time(time.localtime())

    def set_battery(self, reading: Reading[Battery]) -> None:
        if self.battery is None:
            return
        self.battery.display(None if isinstance(reading, Unavailable) else reading.value)
        # Keep a laptop-only icon off desktops while making service failures
        # discoverable even when no battery reading can be displayed.
        issue = f"\nBattery · {reading.message}" if isinstance(reading, Failed) else ""
        self.controls.set_tooltip_text(self.keys.hint("controls", "System controls") + issue)
        self.controls.get_accessible().set_description(issue.strip())

    def bind_notifications(self, feed: Feed) -> None:
        def update(_: object) -> None:
            count, quiet = feed.unread.current, feed.quiet.current
            self.bell.update(bool(count), quiet)
            tip = self.keys.hint("inbox", f"Notifications  ·  {count} unread")
            if quiet:
                tip += "  ·  Do Not Disturb"
            self.inbox.set_tooltip_text(tip)
            self.inbox.get_accessible().set_name(tip)

        for source in (feed.unread, feed.quiet):
            detach = source.subscribe(update)
            self.window.connect("destroy", lambda _, detach=detach: detach())

    def set_time(self, now: time.struct_time) -> None:
        if self.clock is None:
            return
        stamp = time.strftime(self.clock_format, now)
        if self.clock.get_text() != stamp:
            self.clock.set_text(stamp)
            self.clock.set_tooltip_text(time.strftime("%A, %d %B %Y · %Z", now))

    def bind_capture(self, system: SystemState) -> None:
        def update(_: object) -> None:
            for source, reading in system.capture_activity.current.items():
                if isinstance(reading, Unavailable):
                    self.lamps[source].update(False, reading.message)
                else:
                    self.lamps[source].update(reading.value, "")

        for provider in (system.capture_activity, *system.controls.values()):
            detach = provider.subscribe(update)
            self.window.connect("destroy", lambda _, detach=detach: detach())


class TopBars:
    def __init__(
        self,
        catalogue: Catalogue,
        system: SystemState,
        notifications: Feed,
        action: Callable[[str, Gdk.Monitor], None],
        items: dict[str, StatusItem],
        *,
        options: BarOptions,
        keys: Keybindings = DEFAULTS,
    ) -> None:
        self.keys = keys
        self.options = options
        self.catalogue = catalogue
        self.system = system
        self.action = action
        self.views: dict[Gdk.Monitor, TopBar] = {}
        self.servers: dict[Gdk.Monitor, SSHConnection] = {}
        self.notifications = notifications
        self.timer = 0
        self.items = items

    def sync(self, monitors: set[Gdk.Monitor]) -> None:
        # Retain surfaces across rearrangements. Sway adjusts their usable width
        # when the rail moves or collapses.
        for monitor in self.views.keys() - monitors:
            self.views.pop(monitor).window.destroy()
        for monitor in monitors - self.views.keys():
            bar = self.views[monitor] = TopBar(
                self.catalogue,
                monitor,
                self.items,
                self.system.controls,
                options=self.options,
                keys=self.keys,
            )
            bar.inbox.connect("clicked", lambda _, target: self.action("inbox", target), monitor)
            bar.controls.connect("clicked", lambda _, target: self.action("controls", target), monitor)
            bar.bind_notifications(self.notifications)
            if bar.battery is not None and self.system.battery is not None:
                bar.battery.connect("clicked", lambda _, target: self.action("power", target), monitor)
                detach_battery = self.system.battery.subscribe(bar.set_battery)
                bar.window.connect("destroy", lambda _, detach=detach_battery: detach())
            if bar.keyboard is not None:
                bar.keyboard.bind(self.system.keyboard)
            if bar.tray is not None and self.system.tray is not None:
                bar.tray.bind(self.system.tray)
            detach_link = self.system.link.subscribe(bar.network.update)
            bar.window.connect("destroy", lambda _, detach=detach_link: detach())
            bar.bind_capture(self.system)
            bar.server.display(self.servers.get(monitor))
            bar.window.show_all()
        # A hotplug can straddle a minute boundary between timer ticks.
        self.refresh_clocks()

    @property
    def tray_open(self) -> bool:
        return any(bar.tray and bar.tray.is_open for bar in self.views.values())

    def close_tray(self) -> None:
        for bar in self.views.values():
            if bar.tray:
                bar.tray.close()

    def open_tray(self, monitor: Gdk.Monitor | None) -> str:
        """Open the tray for the keyboard. Return the reason if there is nothing to open."""
        if self.system.tray is None:
            return "Tray icons are off."
        reading = self.system.tray.current
        if isinstance(reading, Unavailable):
            return reading.message
        bar = self.views.get(monitor) if monitor else None
        if bar is None or bar.tray is None or not bar.tray.buttons:
            return "No running app has one."
        bar.tray.open()
        return ""

    def workspaces(self, servers: dict[Gdk.Monitor, SSHConnection]) -> None:
        if servers == self.servers:
            return
        self.servers = servers
        for monitor, bar in self.views.items():
            bar.server.display(self.servers.get(monitor))

    def refresh_clocks(self) -> None:
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        if not self.options.clock_enabled or not self.views:
            return
        instant = time.time()
        now = time.localtime(instant)
        for bar in self.views.values():
            bar.set_time(now)
        # Realign to wall time after each tick, hotplug or resume.
        self.timer = GLib.timeout_add(ceil((60 - instant % 60) * 1000), self.tick)

    def tick(self) -> None:
        self.timer = 0
        self.refresh_clocks()

    def stop(self) -> None:
        self.servers.clear()
        self.sync(set())
