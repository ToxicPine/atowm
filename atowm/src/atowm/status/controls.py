"""Monitor-local system controls. Only poll hardware while the panel is open."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from concurrent.futures import Future
from typing import TYPE_CHECKING

from atowm.status import system
from atowm.status.icons import Icon
from atowm.ui.bindings import Gdk, GLib, Gtk, Layer
from atowm.ui.overlay import Overlay
from atowm.ui.widgets import box, label

if TYPE_CHECKING:
    from atowm.session.shell import Shell


class Tile(Gtk.ToggleButton):
    def __init__(self, name: str, icon: str, toggle: Callable[[bool], None]) -> None:
        super().__init__()
        self.name = name
        self.get_style_context().add_class("controlTile")
        content = box(True, 9)
        disc = box(style="disc")
        disc.set_halign(Gtk.Align.CENTER)
        disc.add(Icon(icon))
        content.add(disc)
        caption = label(name)
        caption.set_xalign(0.5)
        content.add(caption)
        self.add(content)
        self.handler = self.connect("toggled", lambda _: toggle(self.get_active()))
        self.set_sensitive(False)

    def display(self, on: bool | None, detail: str = "") -> None:
        with self.handler_block(self.handler):
            self.set_active(bool(on))
        self.set_sensitive(on is not None)
        state = detail or ("Unavailable" if on is None else "On" if on else "Off")
        description = f"{self.name} · {state}"
        self.set_tooltip_text(description)
        self.get_accessible().set_name(description)


class Slider(Gtk.Box):
    def __init__(
        self, name: str, icon: str, change: Callable[[int], None], mute: Callable[[], None] | None = None
    ) -> None:
        super().__init__()
        self.name = name
        self.get_style_context().add_class("controlLevel")
        self.icon = Icon(icon)
        self.muted = False
        self.mute = Gtk.Button() if mute else None
        if self.mute and mute:
            self.mute.add(self.icon)
            self.mute.connect("clicked", lambda _: mute())
            self.add(self.mute)
        else:
            holder = box(style="levelIcon")
            holder.add(self.icon)
            self.add(holder)
        self.scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0 if mute else 1, 100, 1)
        self.scale.set_draw_value(False)
        self.scale.connect("notify::has-focus", self.focus_changed)
        self.scale.get_accessible().set_name(name)
        self.scale.set_tooltip_text(name)
        self.pack_start(self.scale, True, True, 0)
        self.set_sensitive(False)

        def changed(scale: Gtk.Scale) -> None:
            percent = round(scale.get_value())
            scale.set_tooltip_text(f"{name} · {percent}%")
            change(percent)

        self.handler = self.scale.connect("value-changed", changed)

    def focus_changed(self, *_: object) -> None:
        style = self.get_style_context()
        if self.scale.has_focus():
            style.add_class("adjusting")
        else:
            style.remove_class("adjusting")

    def display(self, level: system.Level | None) -> None:
        self.set_sensitive(level is not None)
        with self.scale.handler_block(self.handler):
            self.scale.set_value(level.percent if level else 0)
        state = f"{level.percent}%" if level else "Unavailable"
        self.scale.set_tooltip_text(f"{self.name} · {state}")
        if self.mute:
            self.muted = muted = bool(level and level.muted)
            self.icon.icon = "muted" if muted else "sound"
            self.icon.queue_draw()
            tip = "Unmute" if muted else "Mute"
            self.mute.set_tooltip_text(tip)
            self.mute.get_accessible().set_name(tip)
            style = self.get_style_context()
            if muted:
                style.add_class("muted")
            else:
                style.remove_class("muted")


class Device[T]:
    """Serialize reads and writes per device, coalescing a drag to its latest value."""

    def __init__(
        self, panel: Controls, name: str, read: Callable[[], T], display: Callable[[T | None], None]
    ) -> None:
        self.panel, self.name, self.read, self.display = panel, name, read, display
        self.running = False
        self.pending: dict[str, Callable[[], T]] = {}

    def refresh(self) -> None:
        if not self.running:
            self.submit()

    def submit(self, write: Callable[[], T] | None = None, *, key: str = "value") -> None:
        if self.running:
            if write:
                self.pending[key] = write
            return
        self.running = True
        future = self.panel.ui.pool.submit(write or self.read)
        future.add_done_callback(lambda result: GLib.idle_add(self.done, result, write is not None))

    def done(self, result: Future[T], writing: bool) -> None:
        self.running = False
        visible = self.panel.ui.prompt is self.panel and not self.panel.closing
        try:
            value = result.result()
        except (
            GLib.Error,
            OSError,
            subprocess.SubprocessError,
            ValueError,
            KeyError,
        ) as error:
            if writing and visible:
                self.panel.notify_error(f"Could not change {self.name}", str(error))
                if not self.pending:
                    self.refresh()
                    return
            value = None
        # Commit the final drag position even when dismissed during a write.
        if self.pending:
            self.submit(self.pending.pop(next(iter(self.pending))))
        elif visible:
            self.display(value)


class Controls(Overlay):
    def __init__(self, ui: Shell, monitor: Gdk.Monitor | None) -> None:
        super().__init__(ui, "System controls", "atowm-controls", 588, ui.clear_prompt, monitor)
        fields = box(True, 14, "fields")
        self.body.add(fields)
        tiles = box(spacing=10)
        tiles.set_homogeneous(True)
        fields.add(tiles)
        self.wifi = Tile("Wi-Fi", "wifi", lambda on: self.wlan.submit(lambda: system.wireless(on)))
        self.bluetooth = Tile(
            "Bluetooth", "bluetooth", lambda on: self.bt.submit(lambda: system.bluetooth(on))
        )
        self.quiet = Tile("Do Not Disturb", "moon", self.set_quiet)
        self.quiet.display(ui.bars.quiet)
        toggles = (self.wifi, self.bluetooth, self.quiet)
        for tile in toggles:
            tiles.add(tile)

        levels = box(True, 10)
        fields.add(levels)
        self.brightness = Slider(
            "Brightness", "sun", lambda n: self.light.submit(lambda: system.brightness(n))
        )
        self.volume = Slider(
            "Volume", "sound", lambda n: self.audio.submit(lambda: system.volume(n)), self.mute
        )
        levels.add(self.brightness)
        levels.add(self.volume)
        self.focus_order = (
            *toggles,
            self.brightness.scale,
            self.volume.mute,
            self.volume.scale,
            self.close,
        )
        footer = box(spacing=18, style="actions")
        footer.add(label("Tab   Move", "keys"))
        footer.add(label("Space   Toggle", "keys"))
        footer.add(label("← →   Adjust", "keys"))
        footer.pack_end(label("Esc   Close", "keys"), False, False, 0)
        self.body.add(footer)

        self.wlan = Device(self, "Wi-Fi", system.wireless, self.show_wifi)
        self.bt = Device(self, "Bluetooth", system.bluetooth, self.bluetooth.display)
        self.light = Device(self, "brightness", system.brightness, self.brightness.display)
        self.audio = Device(self, "volume", system.volume, self.volume.display)
        self.refresh()
        timer = GLib.timeout_add_seconds(3, self.refresh)
        self.window.connect("destroy", lambda _: GLib.source_remove(timer))
        target = Layer.get_monitor(self.window)
        if target is not None and (bar := ui.bars.views.get(target)):
            style = bar.controls.get_style_context()
            style.add_class("open")
            self.window.connect("destroy", lambda _: style.remove_class("open"))
        self.show(self.quiet)
        self.window.set_focus_visible(monitor is None)

    def key(self, win: Gtk.Window, event: Gdk.EventKey) -> bool:
        focus = win.get_focus()
        if event.keyval in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
            # A device can disappear while the panel is open. Skip insensitive ancestors too.
            order: list[Gtk.Widget] = [w for w in self.focus_order if w is not None and w.is_sensitive()]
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
            focus.clicked()
            return True
        if isinstance(focus, Gtk.Scale) and event.keyval in (Gdk.KEY_Left, Gdk.KEY_Right):
            # Submit a single step for each press.
            focus.set_value(focus.get_value() + (1 if event.keyval == Gdk.KEY_Right else -1))
            return True
        return super().key(win, event)

    def refresh(self) -> bool:
        for device in (self.wlan, self.bt, self.light, self.audio):
            device.refresh()
        return GLib.SOURCE_CONTINUE

    def show_wifi(self, enabled: bool | None) -> None:
        link = self.ui.bars.link
        self.wifi.display(
            enabled, link[0].label if enabled and link and link[1].startswith("wl") else ""
        )

    def set_quiet(self, on: bool) -> None:
        self.ui.bars.quiet = on
        self.ui.notifications.update_count()
        self.quiet.display(on)

    def mute(self) -> None:
        self.volume.muted = muted = not self.volume.muted
        self.audio.submit(lambda: system.volume(muted=muted), key="mute")
