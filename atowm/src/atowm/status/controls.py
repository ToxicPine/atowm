"""Monitor-local system controls. Only poll hardware while the panel is open."""

from __future__ import annotations

from collections.abc import Callable
from threading import Event
from typing import TYPE_CHECKING

from atowm.status import system
from atowm.status.device import DeviceQueue
from atowm.status.icons import Icon
from atowm.status.levels import Levels
from atowm.ui.bindings import Gdk, GLib, Gtk, Layer, Pango
from atowm.ui.motion import enabled
from atowm.ui.overlay import Overlay
from atowm.ui.widgets import box, label

if TYPE_CHECKING:
    from atowm.session.shell import Shell


class Tile(Gtk.ToggleButton):
    def __init__(self, name: str, icon: str, toggle: Callable[[bool], None]) -> None:
        super().__init__()
        self.name = name
        self.get_style_context().add_class("controlTile")
        self.pending: bool | None = None
        content = self.content = box(True, 9)
        content.set_valign(Gtk.Align.CENTER)
        disc = box(style="disc")
        disc.set_halign(Gtk.Align.CENTER)
        self.icon = Icon(icon)
        disc.add(self.icon)
        content.add(disc)
        # A homogeneous stack reserves two lines even when the caption stands alone.
        self.labels = Gtk.Stack()
        self.labels.set_valign(Gtk.Align.CENTER)
        self.single = label(name)
        self.labels.add_named(self.single, "single")
        lines = box(True, 2)
        self.caption = label(name)
        self.detail = label("", "tileDetail")
        self.detail.set_ellipsize(Pango.EllipsizeMode.END)
        # Let the grid allocate the available width, even for very long device names.
        self.detail.set_max_width_chars(1)
        self.detail.set_single_line_mode(True)
        lines.add(self.caption)
        lines.add(self.detail)
        self.labels.add_named(lines, "detailed")
        self.labels.show_all()
        content.pack_start(self.labels, True, True, 0)
        self.add(content)
        self.toggle = toggle
        self.handler = self.connect("toggled", self.request)
        self.set_sensitive(False)

    def compact(self, compact: bool) -> None:
        self.content.set_orientation(Gtk.Orientation.HORIZONTAL if compact else Gtk.Orientation.VERTICAL)
        for line in (self.single, self.caption, self.detail):
            line.set_xalign(0 if compact else 0.5)
        style = self.get_style_context()
        if compact:
            style.add_class("compact")
        else:
            style.remove_class("compact")
        self.icon.size = 24 if compact else 32
        self.icon.set_size_request(self.icon.size, self.icon.size)

    def request(self, _: Gtk.ToggleButton) -> None:
        self.pending = self.get_active()
        self.toggle(self.pending)

    def describe(self, state: str, detail: str = "") -> None:
        detail = "".join(c if c.isprintable() else " " for c in detail).strip()
        self.detail.set_text(detail)
        self.labels.set_visible_child_name("detailed" if detail else "single")
        description = " · ".join(filter(None, (self.name, state, detail)))
        self.set_tooltip_text(description)
        self.get_accessible().set_name(description)

    def display(self, on: bool | None, detail: str = "") -> None:
        self.pending = None
        self.get_style_context().remove_class("pending")
        self.get_style_context().remove_class("pulse")
        with self.handler_block(self.handler):
            self.set_active(bool(on))
        self.set_sensitive(on is not None)
        self.describe("Unavailable" if on is None else "On" if on else "Off", detail)


def tile_row_sizes(count: int) -> tuple[int, ...]:
    if count <= 3:
        return (count,)
    return ((count + 1) // 2, count // 2)


class Controls(Overlay):
    def __init__(self, ui: Shell, monitor: Gdk.Monitor | None) -> None:
        super().__init__(ui, "System controls", "atowm-controls", 588, ui.clear_prompt, monitor)
        self.held_keys: set[int] = set()
        self.window.connect("key-release-event", self.release_key)
        self.window.connect("focus-out-event", lambda *_: self.held_keys.clear())
        self.stack = Gtk.Stack()
        self.body.add(self.stack)
        self.home = fields = box(True, 14, "fields")
        self.stack.add_named(fields, "home")
        self.page: Levels | None = None
        self.tiles = box(True, 10)
        fields.add(self.tiles)
        self.visible_tiles: tuple[Tile, ...] = ()
        self.radios: dict[Tile, DeviceQueue[system.RadioState | None]] = {}
        self.wifi = self.radio("Wi-Fi", "wifi", system.wireless)
        self.bluetooth = self.radio("Bluetooth", "bluetooth", system.bluetooth)
        self.mobile = self.radio("Mobile Data", "mobile", system.mobile)
        self.quiet = Tile("Do Not Disturb", "moon", self.set_quiet)
        self.quiet.display(ui.bars.quiet)
        self.layout_tiles()

        levels = box(True, 10)
        fields.add(levels)
        target = Layer.get_monitor(self.window)
        rect = target.get_geometry() if target else None
        self.origin = (rect.x, rect.y) if rect else None
        self.light = Levels(self, audio=False)
        self.audio = Levels(self, audio=True)
        self.brightness = self.light.slider
        self.volume = self.audio.slider
        levels.add(self.light.main)
        levels.add(self.audio.main)
        self.focus_order = (
            *self.radios,
            self.quiet,
            self.brightness.scale,
            self.light.picker,
            self.volume.mute,
            self.volume.scale,
            self.audio.picker,
            self.close,
        )
        footer = box(spacing=18, style="actions")
        self.hint = label("", "keys")
        self.escape = label("", "keys")
        footer.add(self.hint)
        footer.pack_end(self.escape, False, False, 0)
        self.body.add(footer)
        self.show_page(None)

        self.refresh()
        timer = GLib.timeout_add_seconds(3, self.refresh)
        self.window.connect("destroy", lambda _: GLib.source_remove(timer))
        if target is not None and (bar := ui.bars.views.get(target)):
            style = bar.controls.get_style_context()
            style.add_class("open")
            self.window.connect("destroy", lambda _: style.remove_class("open"))
        self.show(self.quiet)
        self.window.set_focus_visible(monitor is None)

    def show_page(self, page: Levels | None) -> None:
        previous = self.page
        self.page = page
        self.escape.set_text("Esc   Back" if page else "Esc   Close")
        self.close.set_tooltip_text("Close" if page else "Close  ·  Esc")
        if page:
            self.hint.set_text(
                "Adjusting a level keeps the same output."
                if page.audio
                else "Selection lasts until the panel closes."
            )
            self.stack.set_visible_child(page.page)
            page.open_chooser()
        else:
            self.hint.set_text("Tab   Move     Space   Toggle     ← →   Adjust")
            self.stack.set_visible_child(self.home)
            if previous:
                (previous.picker if previous.picker.get_visible() else self.quiet).grab_focus()

    def release_key(self, _: Gtk.Window, event: Gdk.EventKey) -> bool:
        self.held_keys.discard(event.keyval)
        return False

    def key(self, win: Gtk.Window, event: Gdk.EventKey) -> bool:
        focus = win.get_focus()
        if self.page:
            if event.keyval == Gdk.KEY_Escape:
                self.show_page(None)
                return True
            if self.page.navigate(event.keyval, focus):
                return True
        if event.keyval in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
            # A device can disappear while the panel is open. Skip insensitive ancestors too.
            widgets = self.page.focus_order() if self.page else self.focus_order
            order: list[Gtk.Widget] = [
                w for w in widgets if w is not None and w.is_sensitive() and w.get_visible()
            ]
            backward = event.keyval == Gdk.KEY_ISO_Left_Tab or event.state & Gdk.ModifierType.SHIFT_MASK
            if backward:
                order.reverse()
            index = order.index(focus) + 1 if focus in order else 0
            win.set_focus_visible(True)
            order[index % len(order)].grab_focus()
            return True
        if isinstance(focus, Gtk.Button) and event.keyval in (
            Gdk.KEY_space,
            Gdk.KEY_Return,
            Gdk.KEY_KP_Enter,
        ):
            if event.keyval not in self.held_keys:
                self.held_keys.add(event.keyval)
                focus.clicked()
            return True
        if isinstance(focus, Gtk.Scale) and event.keyval in (Gdk.KEY_Left, Gdk.KEY_Right):
            # Step by a native tick on coarse backlights, even after rounding to percent.
            step = focus.get_adjustment().get_step_increment()
            tick = round(focus.get_value() / step)
            direction = 1 if event.keyval == Gdk.KEY_Right else -1
            focus.set_value(round((tick + direction) * step))
            return True
        return super().key(win, event)

    def refresh(self) -> bool:
        for device in (*self.radios.values(), self.light, self.audio):
            device.refresh()
        return GLib.SOURCE_CONTINUE

    def radio(self, name: str, icon: str, operation: system.RadioOperation) -> Tile:
        superseded = Event()

        def request(on: bool) -> None:
            nonlocal superseded
            superseded.set()
            superseded = Event()
            style = tile.get_style_context()
            style.add_class("pending")
            if enabled(self.ui.catalogue):
                style.add_class("pulse")
            tile.describe("Turning on…" if on else "Turning off…", tile.detail.get_text())
            device.submit(lambda cancel=superseded: system.change_radio(operation, on, cancel))

        def show(state: system.RadioState | None) -> None:
            if state is None:
                tile.display(None)
            else:
                tile.display(state.enabled, state.detail)
            self.layout_tiles()

        tile = Tile(name, icon, request)
        device = DeviceQueue(self, name, lambda: operation(None), show)
        self.radios[tile] = device
        return tile

    def layout_tiles(self) -> None:
        tiles = (*(tile for tile in self.radios if tile.get_sensitive()), self.quiet)
        if tiles == self.visible_tiles:
            return
        focus = self.window.get_focus()
        for tile in self.visible_tiles:
            if isinstance(parent := tile.get_parent(), Gtk.Box):
                parent.remove(tile)
        for child in self.tiles.get_children():
            child.destroy()
        self.visible_tiles = tiles
        start = 0
        for count in tile_row_sizes(len(tiles)):
            row = box(spacing=10)
            row.set_homogeneous(True)
            for tile in tiles[start : start + count]:
                tile.compact(len(tiles) > 3)
                row.add(tile)
            self.tiles.add(row)
            start += count
        self.tiles.show_all()
        if isinstance(focus, Tile):
            (focus if focus in tiles else self.quiet).grab_focus()

    def set_quiet(self, on: bool) -> None:
        self.ui.bars.quiet = on
        self.ui.notifications.update_count()
        self.quiet.display(on)
