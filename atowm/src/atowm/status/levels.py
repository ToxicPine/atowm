"""Device levels and the in-place sound and display choosers."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass
from typing import TYPE_CHECKING

from atowm.status import displays, system
from atowm.status.capture import Sink
from atowm.status.icons import Icon
from atowm.ui.bindings import Gdk, GLib, Gtk
from atowm.ui.motion import enabled
from atowm.ui.widgets import Wheel, box, label, selection_index

if TYPE_CHECKING:
    from atowm.status.controls import Controls


class Slider(Gtk.Box):
    def __init__(
        self,
        name: str,
        icon: str,
        change: Callable[[int], None],
        mute: Callable[[], None] | None = None,
        *,
        compact: bool = False,
    ) -> None:
        super().__init__()
        self.name = name
        self.get_style_context().add_class("controlLevel")
        self.icon = Icon(icon, 24 if compact else 32)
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
            muted = bool(level and level.muted)
            self.icon.icon = "muted" if muted else "sound"
            self.icon.queue_draw()
            tip = "Unmute" if muted else "Mute"
            self.mute.set_tooltip_text(tip)
            self.mute.get_accessible().set_name(f"{tip} {self.name}")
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
        self.failed: Callable[[], None] | None = None
        self.read_error: Exception | None = None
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
            self.read_error = None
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
                    if self.failed:
                        self.failed()
                    self.refresh()
                    return
            self.read_error = error
            value = None
        # Commit the final drag position even when dismissed during a write.
        if self.pending:
            self.submit(self.pending.pop(next(iter(self.pending))))
        elif visible:
            self.display(value)


type Target = Sink | displays.Display
PAGE = 3
ROW_HEIGHT = 68


@dataclass(frozen=True)
class Inventory:
    targets: tuple[Target, ...]
    default: Sink | None = None
    switched: bool = False


class LevelRow:
    def __init__(self, group: Levels, target: Target) -> None:
        self.group, self.target = group, target
        self.level: system.Level | None = None
        self.removed = False
        self.device = Device(group.panel, group.name, self.read, self.settled)
        self.device.failed = self.cancel_switch
        self.widget = box(spacing=12, style="levelRow")
        self.widget.set_size_request(-1, ROW_HEIGHT)
        self.choose = Gtk.Button()
        self.choose.get_style_context().add_class("levelChoice")
        self.choose.set_size_request(171, -1)
        self.choose.connect("clicked", lambda _: group.choose(target))
        self.choose.connect("notify::has-focus", self.focus_changed)
        caption = box(spacing=10)
        lines = box(True, 3)
        lines.set_valign(Gtk.Align.CENTER)
        for text, style in ((target.name, "targetName"), (target.detail, "targetDetail")):
            if text:
                line = label(text, style, 14)
                line.set_xalign(1)
                lines.add(line)
        caption.pack_start(lines, True, True, 0)
        self.tick = Icon("check", 17)
        caption.add(self.tick)
        self.choose.add(caption)
        self.widget.add(self.choose)
        self.slider = Slider(
            f"{target.name} {group.name}",
            group.icon,
            self.adjust,
            self.mute if group.audio else None,
            compact=True,
        )
        self.slider.set_valign(Gtk.Align.CENTER)
        self.slider.scale.connect("scroll-event", group.on_scroll)
        self.widget.pack_start(self.slider, True, True, 0)
        self.percent = label("", "levelPercent")
        self.percent.set_xalign(1)
        self.percent.set_size_request(33, -1)
        self.widget.add(self.percent)
        self.reason = label("", "targetDetail")
        self.reason.set_xalign(0.5)
        self.widget.pack_start(self.reason, True, True, 0)
        self.widget.show_all()
        self.display(None, "Checking…")

    def focus_changed(self, *_: object) -> None:
        style = self.widget.get_style_context()
        if self.choose.has_focus():
            style.add_class("focused")
        else:
            style.remove_class("focused")

    def mark(self, selected: bool) -> None:
        self.tick.set_opacity(1 if selected else 0)
        style = self.widget.get_style_context()
        if selected:
            style.add_class("chosen")
        else:
            style.remove_class("chosen")
        description = " · ".join(
            filter(None, [self.target.name, self.target.detail, "Selected" if selected else ""])
        )
        self.choose.set_tooltip_text(description)
        self.choose.get_accessible().set_name(description)

    def read(self, percent: int | None = None, *, muted: bool | None = None) -> system.Level:
        target = self.target
        if self.removed:
            raise ValueError("Device disconnected")
        if isinstance(target, Sink):
            if target not in self.group.monitor.sinks:
                raise ValueError("Output disconnected")
            return system.volume(target, percent, muted=muted)
        return displays.brightness(target, percent)

    def cancel_switch(self) -> None:
        if self.group.waiting == self.target:
            self.group.waiting = None

    def settled(self, level: system.Level | None) -> None:
        if self.removed:
            return
        self.slider.get_style_context().remove_class("pulse")
        if self.group.selected == self.target:
            self.group.slider.get_style_context().remove_class("pulse")
        reason = ""
        if isinstance(self.device.read_error, PermissionError):
            reason = "Permission needed"
        elif isinstance(self.target, displays.Display) and not self.target.connector and level is None:
            reason = "Cannot identify display"
        self.display(level, reason)
        if self.group.waiting == self.target:
            self.cancel_switch()
            if level and self.group.panel.page is self.group:
                self.group.choose(self.target)

    def display(self, level: system.Level | None, reason: str = "") -> None:
        if self.removed:
            return
        self.level = level
        self.choose.set_sensitive(level is not None)
        self.slider.set_visible(level is not None)
        self.percent.set_visible(level is not None)
        self.reason.set_visible(level is None)
        self.reason.set_text(reason or ("Unavailable" if self.group.audio else "No brightness control"))
        self.slider.display(level)
        if level:
            self.percent.set_text(f"{level.percent}%")
        if self.group.selected == self.target:
            self.group.slider.display(level)
            if not level:
                self.group.slider.scale.set_tooltip_text(self.reason.get_text())

    def adjust(self, percent: int) -> None:
        if self.level is None:
            return
        self.display(system.Level(percent, self.level.muted))
        self.device.submit(lambda: self.read(percent))

    def mute(self) -> None:
        if self.level is None:
            return
        muted = not self.level.muted
        self.display(system.Level(self.level.percent, muted))
        if enabled(self.group.panel.ui.catalogue):
            self.slider.get_style_context().add_class("pulse")
            if self.target == self.group.selected:
                self.group.slider.get_style_context().add_class("pulse")
        self.device.submit(lambda: self.read(muted=muted), key="mute")


class Levels:
    """One main slider, with one independent write queue per physical target."""

    def __init__(self, panel: Controls, *, audio: bool) -> None:
        self.panel, self.audio = panel, audio
        self.monitor = panel.ui.bars.monitor
        self.name = "Volume" if audio else "Brightness"
        self.icon = "sound" if audio else "sun"
        self.rows: dict[Target, LevelRow] = {}
        self.selected: Target | None = None
        self.waiting: Target | None = None
        self.drag: Target | None = None
        self.inventory = Device(
            panel, "sound output" if audio else "display", self.discover, self.update
        )
        self.main = box()
        self.slider = Slider(self.name, self.icon, self.adjust, self.mute if audio else None)
        self.slider.scale.connect("button-press-event", self.start_drag)
        self.slider.scale.connect("button-release-event", self.end_drag)
        self.slider.scale.connect("grab-broken-event", self.end_drag)
        self.main.pack_start(self.slider, True, True, 0)
        self.picker = Gtk.Button()
        self.picker.get_style_context().add_class("levelPicker")
        self.picker.set_size_request(139, -1)
        self.picker.connect("clicked", lambda _: panel.show_page(self))
        self.caption = label("", "targetName", 10)
        title = box(spacing=8)
        title.pack_start(self.caption, True, True, 0)
        title.add(Icon("next", 15))
        self.picker.add(title)
        self.main.add(self.picker)
        self.picker.show_all()
        self.picker.set_no_show_all(True)
        self.picker.hide()

        self.page = box(True, 6, "fields")
        panel.stack.add_named(self.page, self.name)
        header = box(spacing=10)
        header.set_size_request(-1, 32)
        self.back = Gtk.Button()
        self.back.get_style_context().add_class("levelBack")
        self.back.connect("clicked", lambda _: panel.show_page(None))
        self.back.get_accessible().set_name("Back to System Controls")
        heading = box(spacing=8)
        heading.add(Icon("back", 18))
        heading.add(label("Sound output" if audio else self.name))
        self.back.add(heading)
        header.add(self.back)
        self.position = label("", "targetDetail")
        header.pack_end(self.position, False, False, 0)
        self.page.add(header)
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.EXTERNAL)
        self.scroll.set_min_content_height(PAGE * ROW_HEIGHT)
        self.listing = box(True)
        self.scroll.add(self.listing)
        self.page.add(self.scroll)
        self.wheel = Wheel()
        self.page.add_events(Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.SMOOTH_SCROLL_MASK)
        self.page.connect("scroll-event", self.on_scroll)
        self.scroll.connect("scroll-event", self.on_scroll)
        self.listing.connect("size-allocate", self.reveal)
        panel.window.connect_after("set-focus", self.reveal)

    def discover(self, select: Sink | None = None) -> Inventory:
        if not self.audio:
            return Inventory(displays.discover(self.panel.origin))
        sinks = self.monitor.sinks
        if select and select not in sinks:
            raise ValueError("Output disconnected")
        if not sinks:
            return Inventory(())
        try:
            ident = system.default_sink(select)
        except (OSError, subprocess.SubprocessError, ValueError):
            if select:
                raise
            return Inventory(sinks)
        default = next((s for s in sinks if s.ident == ident), None)
        return Inventory(sinks, default, select is not None)

    def refresh(self) -> None:
        self.inventory.refresh()

    def update(self, data: Inventory | None) -> None:
        if data is None:
            data = Inventory(())
        changed = tuple(self.rows) != data.targets
        if changed:
            for target in self.rows.keys() - set(data.targets):
                row = self.rows.pop(target)
                row.cancel_switch()
                row.removed = True
                row.device.pending.clear()
                row.widget.destroy()
            for i, target in enumerate(data.targets):
                if target not in self.rows:
                    row = self.rows[target] = LevelRow(self, target)
                    self.listing.add(row.widget)
                self.listing.reorder_child(self.rows[target].widget, i)
            self.rows = {t: self.rows[t] for t in data.targets}
        if self.audio:
            if self.selected != data.default:
                self.slider.get_style_context().remove_class("pulse")
            self.selected = data.default
        elif self.selected is None:
            self.selected = next(
                (t for t in data.targets if isinstance(t, displays.Display) and t.here), None
            )
        self.sync()
        if self.panel.page is self:
            if data.switched or not self.rows:
                self.panel.show_page(None)
            elif changed:
                self.focus_selected()
        for item in self.rows.values():
            item.device.refresh()

    def sync(self) -> None:
        row = self.rows.get(self.selected) if self.selected else None
        self.slider.display(row.level if row else None)
        if row and row.level is None:
            self.slider.scale.set_tooltip_text(row.reason.get_text())
        show = len(self.rows) > 1 or (bool(self.rows) and not row)
        self.picker.set_visible(show)
        name = row.target.name if row else "Choose"
        self.caption.set_text(name)
        self.caption.set_tooltip_text(name)
        self.picker.get_accessible().set_name(f"{self.name} · {name}")
        for target, item in self.rows.items():
            item.mark(target == self.selected)
        self.reveal()

    def choose(self, target: Target) -> None:
        self.waiting = None
        if isinstance(target, Sink) and target != self.selected:
            # Let a just-lowered headphone level reach the device before routing sound.
            if self.rows[target].device.running:
                self.waiting = target
                return
            self.inventory.submit(lambda: self.discover(target))
            return
        self.selected = target
        self.sync()
        self.panel.show_page(None)

    def start_drag(self, *_: object) -> bool:
        self.drag = self.selected
        return False

    def end_drag(self, *_: object) -> bool:
        self.drag = None
        self.sync()
        return False

    def adjust(self, percent: int) -> None:
        if self.drag and self.drag != self.selected:
            return
        if self.selected and (row := self.rows.get(self.selected)):
            row.adjust(percent)

    def mute(self) -> None:
        if self.selected and (row := self.rows.get(self.selected)):
            row.mute()

    def focus_order(self) -> list[Gtk.Widget]:
        order: list[Gtk.Widget] = [self.back]
        for row in self.rows.values():
            order.append(row.choose)
            if row.slider.mute:
                order.append(row.slider.mute)
            order.append(row.slider.scale)
        return [*order, self.panel.close]

    def focus_selected(self) -> None:
        row = self.rows.get(self.selected) if self.selected else None
        if not row or not row.choose.is_sensitive():
            row = next((r for r in self.rows.values() if r.choose.is_sensitive()), None)
        (row.choose if row else self.back).grab_focus()
        self.reveal()

    def index(self, focus: Gtk.Widget | None) -> int:
        return next(
            (
                i
                for i, row in enumerate(self.rows.values())
                if focus and (focus == row.widget or focus.is_ancestor(row.widget))
            ),
            0,
        )

    def reveal(self, *_: object) -> None:
        if self.panel.page is not self or not self.rows or self.panel.closing:
            return
        index = self.index(self.panel.window.get_focus())
        rect = list(self.rows.values())[index].widget.get_allocation()
        self.scroll.get_vadjustment().clamp_page(rect.y, rect.y + rect.height)
        hint = "Choose default output" if self.audio else "Choose slider target"
        text = f"{index + 1} / {len(self.rows)}" if len(self.rows) > PAGE else hint
        if self.position.get_text() != text:
            self.position.set_text(text)

    def move(self, index: int, focus: Gtk.Widget | None) -> None:
        row = list(self.rows.values())[index]
        if not row.choose.get_sensitive():
            row.widget.set_can_focus(True)
            row.widget.grab_focus()
        elif isinstance(focus, Gtk.Scale):
            row.slider.scale.grab_focus()
        else:
            row.choose.grab_focus()
        self.reveal()

    def navigate(self, key: int, focus: Gtk.Widget | None) -> bool:
        index = selection_index(key, self.index(focus), len(self.rows), PAGE)
        if index is None or not self.rows:
            return False
        self.move(index, focus)
        return True

    def on_scroll(self, _: Gtk.Widget, event: Gdk.EventScroll) -> bool:
        if self.rows and (step := self.wheel.step(event)):
            focus = self.panel.window.get_focus()
            self.move(max(0, min(len(self.rows) - 1, self.index(focus) + step)), focus)
        return True
