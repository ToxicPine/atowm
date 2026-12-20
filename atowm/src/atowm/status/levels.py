"""Device levels and the in-place sound and display choosers."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from atowm.status import displays, system
from atowm.status.capture import Sink
from atowm.status.device import DeviceQueue
from atowm.status.icons import Icon
from atowm.ui.bindings import Gdk, Gtk, Pango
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
            step = max(1, 100 / level.maximum) if level else 1
            self.scale.set_increments(step, max(10, step))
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


type Target = Sink | displays.Display
ROWS_PER_PAGE = 3
ROW_HEIGHT = 68


@dataclass(frozen=True)
class Inventory:
    targets: tuple[Target, ...]
    default: Sink | None = None


class LevelRow:
    def __init__(self, group: Levels, target: Target) -> None:
        self.group, self.target = group, target
        self.level: system.Level | None = None
        self.removed = False
        self.device = DeviceQueue(
            group.panel, f"{group.name.lower()} on {target.name}", self.sync_level, self.settled
        )
        self.widget = box(spacing=12, style="levelRow")
        self.widget.set_size_request(-1, ROW_HEIGHT)
        self.choose = Gtk.Button()
        self.choose.get_style_context().add_class("levelChoice")
        self.choose.set_size_request(144, -1)
        self.choose.connect("clicked", lambda _: group.choose(target))
        self.choose.connect("notify::has-focus", self.focus_changed)
        caption = box(spacing=7)
        lines = box(True, 3)
        lines.set_valign(Gtk.Align.CENTER)
        for text, style in ((target.name, "targetName"), (target.detail, "targetDetail")):
            if text:
                line = label(text, style, 11)
                line.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
                line.set_xalign(1)
                lines.add(line)
        self.tick = Icon("check", 17)
        caption.add(self.tick)
        caption.pack_start(lines, True, True, 0)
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

    def sync_level(self, percent: int | None = None, *, muted: bool | None = None) -> system.Level:
        target = self.target
        if self.removed:
            raise ValueError("Device disconnected")
        if isinstance(target, Sink):
            if target not in self.group.pipewire.sinks:
                raise ValueError("Output disconnected")
            return system.volume(target, percent, muted=muted)
        if target.bus and percent is not None and (last := self.device.confirmed):
            return displays.brightness(target, percent, maximum=last.maximum)
        return displays.brightness(target, percent)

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
        self.display(replace(self.level, percent=percent))
        self.device.submit(lambda: self.sync_level(percent))

    def mute(self) -> None:
        if self.level is None:
            return
        muted = not self.level.muted
        self.display(replace(self.level, muted=muted))
        if enabled(self.group.panel.ui.catalogue):
            self.slider.get_style_context().add_class("pulse")
            if self.target == self.group.selected:
                self.group.slider.get_style_context().add_class("pulse")
        self.device.submit(lambda: self.sync_level(muted=muted), key="mute")


class Levels:
    """One main slider, with one independent write queue per physical target."""

    def __init__(self, panel: Controls, *, audio: bool) -> None:
        self.panel, self.audio = panel, audio
        self.pipewire = panel.ui.bars.monitor
        self.name = "Volume" if audio else "Brightness"
        self.icon = "sound" if audio else "sun"
        self.rows: dict[Target, LevelRow] = {}
        self.selected: Target | None = None
        self.deferred_sink: Sink | None = None
        self.drag: Target | None = None
        self.inventory = DeviceQueue(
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
        self.caption.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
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
        self.scroll.set_min_content_height(ROWS_PER_PAGE * ROW_HEIGHT)
        self.listing = box(True)
        self.scroll.add(self.listing)
        self.page.add(self.scroll)
        self.wheel = Wheel()
        self.page.add_events(Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.SMOOTH_SCROLL_MASK)
        self.page.connect("scroll-event", self.on_scroll)
        self.scroll.connect("scroll-event", self.on_scroll)
        self.listing.connect("size-allocate", self.reveal)
        panel.window.connect_after("set-focus", self.reveal)

    def discover(self) -> Inventory:
        if not self.audio:
            return Inventory(displays.discover(self.panel.origin))
        sinks = self.pipewire.sinks
        if not sinks:
            return Inventory(())
        try:
            ident = system.default_sink()
        except (OSError, subprocess.SubprocessError, ValueError):
            return Inventory(sinks)
        return Inventory(sinks, next((s for s in sinks if s.ident == ident), None))

    def route(self, target: Sink) -> Inventory:
        if target not in self.pipewire.sinks:
            raise ValueError("Output disconnected")
        system.select_sink(target)
        return Inventory(self.pipewire.sinks, target)

    def refresh(self) -> None:
        self.inventory.refresh()

    def update(self, data: Inventory | None) -> None:
        if data is None:
            data = Inventory(())
        changed = tuple(self.rows) != data.targets
        if changed:
            for target in self.rows.keys() - set(data.targets):
                row = self.rows.pop(target)
                if target == self.deferred_sink:
                    self.deferred_sink = None
                row.removed = True
                row.device.disconnect()
                row.widget.destroy()
            for i, target in enumerate(data.targets):
                if target not in self.rows:
                    row = self.rows[target] = LevelRow(self, target)
                    self.listing.add(row.widget)
                self.listing.reorder_child(self.rows[target].widget, i)
            self.rows = {t: self.rows[t] for t in data.targets}
        if self.audio and not self.deferred_sink:
            if self.selected != data.default:
                self.slider.get_style_context().remove_class("pulse")
            self.selected = data.default
        elif self.selected is None:
            self.selected = next(
                (t for t in data.targets if isinstance(t, displays.Display) and t.here), None
            )
        self.sync()
        if self.panel.page is self:
            if not self.rows:
                self.panel.show_page(None)
            elif changed:
                self.focus_selected()
        for target, item in self.rows.items():
            # DDC transactions are slow. Probe once per monitor connection,
            # then refresh on opening the chooser and after every write.
            if isinstance(target, displays.Display) and target.bus and item.level is not None:
                continue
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
        if isinstance(target, Sink) and target != self.selected:
            if self.deferred_sink:
                self.rows[self.deferred_sink].device.after_write = None
                self.deferred_sink = None
            queue = self.rows[target].device
            if queue.writing:
                # Show the new output now, but wait for any headphone volume
                # adjustment to succeed before routing audio to it.
                self.deferred_sink = target
                queue.after_write = self.route_after_level
            else:
                self.inventory.submit(lambda: self.route(target))
        self.selected = target
        self.sync()
        self.panel.show_page(None)

    def route_after_level(self, success: bool) -> None:
        target, self.deferred_sink = self.deferred_sink, None
        if target and success:
            self.inventory.submit(lambda: self.route(target))
        elif self.panel.ui.prompt is self.panel and not self.panel.closing:
            self.inventory.refresh()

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

    def open_chooser(self) -> None:
        for target, row in self.rows.items():
            if isinstance(target, displays.Display) and target.bus:
                row.device.refresh()
        self.focus_selected()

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
        text = f"{index + 1} / {len(self.rows)}" if len(self.rows) > ROWS_PER_PAGE else hint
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
        current = self.index(focus)
        if focus in (self.back, self.panel.close) and key == Gdk.KEY_Down:
            current = -1
        index = selection_index(key, current, len(self.rows), ROWS_PER_PAGE)
        if index is None or not self.rows:
            return False
        self.move(index, focus)
        return True

    def on_scroll(self, _: Gtk.Widget, event: Gdk.EventScroll) -> bool:
        if self.rows and (step := self.wheel.step(event)):
            focus = self.panel.window.get_focus()
            self.move(max(0, min(len(self.rows) - 1, self.index(focus) + step)), focus)
        return True
