"""Device levels and the in-place sound and display choosers."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING

from atowm.status import displays, system
from atowm.status.capture import Sink
from atowm.status.device import Failed, Reading, Unavailable
from atowm.status.targets import Inventory, Target
from atowm.ui import glyphs
from atowm.ui.bindings import Gdk, Gtk, Pango
from atowm.ui.motion import enabled
from atowm.ui.overlay import VerticalScroll
from atowm.ui.widgets import TextLines, box, label, position_text, selection_index, set_class

if TYPE_CHECKING:
    from atowm.status.controls import Controls


class Slider(Gtk.Box):
    def __init__(
        self,
        name: str,
        icon: glyphs.Glyph,
        change: Callable[[int], None],
        mute: Callable[[], None] | None = None,
        *,
        compact: bool = False,
    ) -> None:
        super().__init__()
        self.name = name
        self.get_style_context().add_class("controlLevel")
        self.icon = glyphs.Icon(icon, 24 if compact else 32)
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
        set_class(self, "adjusting", self.scale.has_focus())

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
            self.icon.display(glyphs.MUTED if muted else glyphs.SOUND)
            tip = "Unmute" if muted else "Mute"
            self.mute.set_tooltip_text(tip)
            self.mute.get_accessible().set_name(f"{tip} {self.name}")
            set_class(self, "muted", muted)


ROWS_PER_PAGE = 3
ROW_HEIGHT = 72


class LevelRow:
    def __init__(self, group: Levels, target: Target) -> None:
        self.group, self.target = group, target
        self.level: system.Level | None = None
        self.device = group.inventory.levels[target]
        self.widget = box(spacing=12, style="levelRow")
        self.widget.set_size_request(-1, ROW_HEIGHT)
        self.choose = Gtk.Button()
        self.choose.get_style_context().add_class("levelChoice")
        self.choose.set_size_request(144, -1)
        self.choose.connect("clicked", lambda _: group.choose(target))
        self.choose.connect("notify::has-focus", self.focus_changed)
        caption = box(spacing=7)
        lines = TextLines()
        lines.set_valign(Gtk.Align.CENTER)
        self.detail = "This display" if target == group.local else target.detail
        for text, style in ((target.name, "targetName"), (self.detail, "targetDetail")):
            if text:
                line = label(text, style, 11)
                line.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
                line.set_xalign(1)
                lines.add(line)
        self.tick = glyphs.Icon(glyphs.CHECK, 17)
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
        self.slider.scale.connect("scroll-event", group.scroll_scale)
        self.widget.pack_start(self.slider, True, True, 0)
        self.percent = label("", "levelPercent")
        self.percent.set_xalign(1)
        self.percent.set_size_request(33, -1)
        self.widget.add(self.percent)
        self.reason = label("", "targetDetail", 24)
        self.reason.set_xalign(0.5)
        self.widget.pack_start(self.reason, True, True, 0)
        self.widget.show_all()
        self.widget.set_no_show_all(True)
        self.unsubscribe = self.device.subscribe(self.settled)

    def focus_changed(self, *_: object) -> None:
        set_class(self.widget, "focused", self.choose.has_focus())

    def mark(self, selected: bool) -> None:
        self.tick.set_opacity(1 if selected else 0)
        set_class(self.widget, "chosen", selected)
        description = " · ".join(
            filter(None, [self.target.name, self.detail, "Selected" if selected else ""])
        )
        self.choose.set_tooltip_text(description)
        self.choose.get_accessible().set_name(description)

    def settled(self, reading: Reading[system.Level]) -> None:
        if isinstance(reading, Unavailable) or not reading.pending:
            self.slider.get_style_context().remove_class("pulse")
            if self.group.selected == self.target:
                self.group.slider.get_style_context().remove_class("pulse")
        if not isinstance(reading, Unavailable):
            self.display(reading.value)
        else:
            self.display(None, reading.message)

    def display(self, level: system.Level | None, reason: str = "") -> None:
        self.level = level
        self.choose.set_sensitive(level is not None)
        self.slider.set_visible(level is not None)
        self.percent.set_visible(level is not None)
        self.reason.set_visible(level is None)
        self.reason.set_text(reason)
        self.reason.set_tooltip_text(reason)
        self.slider.display(level)
        if level:
            self.percent.set_text(f"{level.percent}%")
        if self.group.selected == self.target and not self.group.failed:
            self.group.slider.display(level)
            if not level:
                self.group.slider.scale.set_tooltip_text(self.reason.get_text())
            self.group.main.set_tooltip_text(reason or None)
            self.group.slider.scale.get_accessible().set_description(reason)

    def adjust(self, percent: int) -> None:
        if self.level is None:
            return
        device = self.device
        device.submit(lambda: device.level(percent), replace(self.level, percent=percent))

    def mute(self) -> None:
        if self.level is None:
            return
        muted = not self.level.muted
        device = self.device
        device.submit(lambda: device.level(muted=muted), replace(self.level, muted=muted), key="mute")
        if enabled(self.group.panel.ui.catalogue):
            self.slider.get_style_context().add_class("pulse")
            if self.target == self.group.selected:
                self.group.slider.get_style_context().add_class("pulse")


class Levels:
    """One main slider, with one independent write queue per physical target."""

    def __init__(self, panel: Controls, *, audio: bool) -> None:
        self.panel, self.audio = panel, audio
        self.name = "Volume" if audio else "Brightness"
        self.icon = glyphs.SOUND if audio else glyphs.SUN
        self.rows: dict[Target, LevelRow] = {}
        self.selected: Target | None = None
        self.local: displays.Display | None = None
        self.issue = ""
        self.failed = False
        self.drag: Target | None = None
        self.inventory = panel.ui.system.audio if audio else panel.ui.system.light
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
        title.add(glyphs.Icon(glyphs.NEXT, 15))
        self.picker.add(title)
        self.main.add(self.picker)
        self.picker.show_all()
        self.picker.set_no_show_all(True)
        self.picker.hide()

        self.page = box(True, 10, "fields")
        panel.stack.add_named(self.page, self.name)
        header = box(spacing=10)
        header.set_size_request(-1, 32)
        self.back = Gtk.Button()
        self.back.get_style_context().add_class("levelBack")
        self.back.connect("clicked", lambda _: panel.show_page(None))
        self.back.get_accessible().set_name("Back to System Controls")
        heading = box(spacing=8)
        heading.add(glyphs.Icon(glyphs.BACK, 18))
        heading.add(label("Sound output" if audio else self.name))
        self.back.add(heading)
        header.add(self.back)
        self.position = label("", "position", 26)
        header.pack_end(self.position, False, False, 0)
        self.page.add(header)
        self.scroll = VerticalScroll()
        self.scroll.set_min_content_height(ROWS_PER_PAGE * ROW_HEIGHT)
        self.listing = box(True)
        self.scroll.add(self.listing)
        self.page.add(self.scroll)
        self.listing.connect("size-allocate", self.reveal)
        panel.window.connect_after("set-focus", self.reveal)

        unsubscribe = self.inventory.subscribe(self.update)

        def detach(_: Gtk.Window) -> None:
            unsubscribe()
            for row in self.rows.values():
                row.unsubscribe()

        panel.window.connect("destroy", detach)

    def update(self, reading: Reading[Inventory]) -> None:
        self.failed = isinstance(reading, Failed)
        self.listing.set_sensitive(not self.failed)
        if isinstance(reading, Failed):
            self.issue = reading.message
            self.sync()
            return
        data = (
            reading.value
            if not isinstance(reading, Unavailable)
            else Inventory((), issue=reading.message)
        )
        self.issue = data.issue
        local = data.local(self.panel.origin)
        moved = local != self.local
        self.local = local
        changed = tuple(self.rows) != data.targets or moved
        if changed:
            for target in set(self.rows) if moved else self.rows.keys() - set(data.targets):
                row = self.rows.pop(target)
                row.unsubscribe()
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
            self.selected = self.local
        self.sync()
        if self.panel.page is self:
            if not self.rows:
                self.panel.show_page(None)
            elif changed:
                self.focus_selected()

    def sync(self) -> None:
        row = self.rows.get(self.selected) if self.selected else None
        self.slider.display(row.level if row and not self.failed else None)
        reason = self.issue or (row.reason.get_text() if row and not row.level else "")
        if reason:
            self.slider.scale.set_tooltip_text(reason)
        self.main.set_tooltip_text(reason or None)
        self.slider.scale.get_accessible().set_description(reason)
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
            self.inventory.choose(target)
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
        self.scroll.reveal(list(self.rows.values())[index].widget)
        hint = "Choose default output" if self.audio else "Choose slider target"
        text = position_text(index, len(self.rows)) if len(self.rows) > ROWS_PER_PAGE else hint
        if self.failed:
            text = self.issue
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
        if index is None or not self.rows or self.failed:
            return False
        self.move(index, focus)
        return True

    def scroll_scale(self, _: Gtk.Scale, event: Gdk.EventScroll) -> bool:
        # A wheel over a scale browses devices, even at the end of the list.
        self.scroll.event(event)
        return True
