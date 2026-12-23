"""Shared GTK controls and list navigation."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import cached_property
from html import escape

from atowm_common.gtk import LINE_GAP, show_truncated

from atowm.keybindings import Rows
from atowm.theme import COLORS
from atowm.ui import glyphs
from atowm.ui.bindings import Gdk, Gtk, Pango


def set_class(widget: Gtk.Widget, name: str, active: bool) -> None:
    style = widget.get_style_context()
    if active:
        style.add_class(name)
    else:
        style.remove_class(name)


def box(vertical: bool = False, spacing: int = 0, style: str | None = None) -> Gtk.Box:
    widget = Gtk.Box(
        orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL, spacing=spacing
    )
    if style:
        widget.get_style_context().add_class(style)
    return widget


class TextLines(Gtk.Box):
    """Stack single-line captions, titles and details on the same baselines as wrapped text."""

    def __init__(self, style: str | None = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=LINE_GAP)
        self.get_style_context().add_class("textLines")
        if style:
            self.get_style_context().add_class(style)


def field_group(
    title: str | Gtk.Label, control: Gtk.Widget, *, focus: Gtk.Widget | None = None
) -> Gtk.Box:
    """Keep the label close to its input, including compound search controls."""
    caption = label(title.upper(), "field") if isinstance(title, str) else title
    # Tracked spaces can make GTK reserve two lines for an unwrapped caption.
    caption.set_single_line_mode(True)
    caption.set_ellipsize(Pango.EllipsizeMode.END)
    caption.set_mnemonic_widget(focus or control)
    group = box(True, 8)
    group.add(caption)
    group.add(control)
    return group


def search_entry(placeholder: str) -> Gtk.Entry:
    entry = Gtk.Entry(placeholder_text=placeholder)
    entry.set_width_chars(8)
    entry.set_icon_from_icon_name(Gtk.EntryIconPosition.PRIMARY, "edit-find-symbolic")
    entry.set_icon_activatable(Gtk.EntryIconPosition.PRIMARY, False)
    return entry


def label(text: str, style: str | None = None, limit: int | None = None) -> Gtk.Label:
    widget = Gtk.Label(label=text, xalign=0)
    if style:
        widget.get_style_context().add_class(style)
    if limit:
        widget.set_single_line_mode(True)
        widget.set_ellipsize(Pango.EllipsizeMode.END)
        widget.set_max_width_chars(limit)
        widget.set_tooltip_text(text)
    return widget


def _center_ink(text: Gtk.Label, *_: object) -> None:
    # GTK centers the entire line box, including unused ascenders/descenders.
    # A one-sided margin shifts its center by half the margin.
    layout = text.get_layout()
    if text.get_ellipsize() != Pango.EllipsizeMode.NONE:
        # Before allocation a narrow source label can consist solely of an ellipsis.
        layout = layout.copy()
        layout.set_width(-1)
    ink, line = layout.get_pixel_extents()
    offset = 2 * (line.y - ink.y) + line.height - ink.height
    text.set_margin_top(max(0, offset))
    text.set_margin_bottom(max(0, -offset))


SHIFT = Gdk.ModifierType.SHIFT_MASK
CTRL = Gdk.ModifierType.CONTROL_MASK
ALT = Gdk.ModifierType.MOD1_MASK
SHORTCUTS = CTRL | ALT | Gdk.ModifierType.SUPER_MASK | Gdk.ModifierType.MOD4_MASK


def watch_modifiers(widget: Gtk.Widget, update: Callable[[int], None]) -> None:
    """Use the seat state, including modifiers already held when a dialog opens."""
    keymap = Gdk.Keymap.get_for_display(widget.get_display())

    def changed(*_: object) -> None:
        window = widget.get_toplevel()
        active = isinstance(window, Gtk.Window) and window.has_toplevel_focus()
        update(keymap.get_modifier_state() & (SHIFT | SHORTCUTS) if active else 0)

    def mapped(*_: object) -> None:
        nonlocal handler, focus_handler
        handler = keymap.connect("state-changed", changed)
        focus_handler = widget.get_toplevel().connect("notify::has-toplevel-focus", changed)
        changed()

    def unmapped(*_: object) -> None:
        keymap.disconnect(handler)
        widget.get_toplevel().disconnect(focus_handler)

    handler = focus_handler = 0
    widget.connect("map", mapped)
    widget.connect("unmap", unmapped)


class KeyHints(Gtk.Label):
    """Keep the footer on one baseline, with one em inside a pair and two between pairs."""

    def __init__(self, *bindings: tuple[str, str], clip: bool = False) -> None:
        super().__init__(xalign=0)
        self.get_style_context().add_class("keys")
        self.modifiers = 0
        self.available = 0
        self.variants: dict[int, Rows] = {}
        if clip:
            self.set_ellipsize(Pango.EllipsizeMode.END)
            self.set_max_width_chars(1)
            self.connect("size-allocate", self.fit)
        self.set_hints(*bindings)
        watch_modifiers(self, self.render)

    def fit(self, _: Gtk.Widget, rect: Gdk.Rectangle) -> None:
        if rect.width != self.available:
            self.available = rect.width
            self.render(self.modifiers)

    def set_hints(
        self,
        *bindings: tuple[str, str],
        shift: Rows = (),
        ctrl: Rows = (),
        ctrl_shift: Rows = (),
        alt: Rows = (),
    ) -> None:
        self.variants = {0: bindings, CTRL: ctrl, CTRL | SHIFT: ctrl_shift, ALT: alt, SHIFT: shift}
        if any(keys == "Tab" for keys, _ in bindings):
            self.variants[SHIFT] = (*shift, ("Shift+Tab", "Previous"))
        self.render(self.modifiers)

    def set_note(self, text: str) -> None:
        self.variants = {0: (("", text),)}
        self.render(self.modifiers)

    def render(self, modifiers: int) -> None:
        self.modifiers = modifiers
        bindings = self.variants.get(modifiers, ())
        color = COLORS["glassHighlight"]
        # Drop complete trailing pairs before cutting a key or its action in half.
        pairs = [
            f'<span foreground="{color}">{escape(keys)}</span>\u2003{escape(action)}'
            if keys
            else escape(action)
            for keys, action in bindings
        ]
        markup = "\u2003\u2003".join(pairs)
        tooltip = None
        if self.available and pairs:
            layout = self.create_pango_layout("")
            layout.set_markup(markup, -1)
            if layout.get_pixel_size()[0] > self.available:
                tooltip = layout.get_text()
                # A trailing note can ellipsize while preceding shortcuts stay visible.
                while pairs and bindings[-1][0] and layout.get_pixel_size()[0] > self.available:
                    pairs.pop()
                    markup = "\u2003\u2003".join(pairs)
                    layout.set_markup(markup, -1)
        if self.get_tooltip_text() != tooltip:
            self.set_tooltip_text(tooltip)
        if self.get_label() != markup:
            self.set_markup(markup)


def clipped_label(
    text: str, style: str, limit: int, *, tooltip_target: Gtk.Widget | None = None
) -> Gtk.Label:
    """Offer the full text on the label or its focusable control when clipped."""
    widget = label(text, style, limit)
    widget.set_tooltip_text(None)
    if tooltip_target is None:
        widget.set_has_tooltip(True)
        widget.connect("query-tooltip", show_truncated)
    else:
        tooltip_target.set_has_tooltip(True)
        tooltip_target.connect_object("query-tooltip", show_truncated, widget)
    return widget


def optical_label(text: str, style: str, limit: int | None = None) -> Gtk.Label:
    """Center the visible ink of a short heading or glyph, including after a font change."""
    widget = clipped_label(text, style, limit) if limit else label(text, style)
    for signal in ("realize", "style-updated", "notify::label"):
        widget.connect(signal, _center_ink)
    return widget


def button(
    text: str, callback: Callable[[Gtk.Button], object], tip: str | None = None, style: str | None = None
) -> Gtk.Button:
    widget = Gtk.Button(label=text)
    if tip:
        widget.set_tooltip_text(tip)
    if style:
        widget.get_style_context().add_class(style)
    widget.connect("clicked", callback)
    return widget


@dataclass(frozen=True)
class MenuAction:
    text: str
    icon: glyphs.Glyph
    callback: Callable[[], object]
    destructive: bool


class ActionMenu(Gtk.MenuButton):
    """GTK flips or slides the menu at screen edges.

    A menu owns a toplevel surface, so each one is only built when it first opens.
    """

    def __init__(
        self,
        title: str,
        *,
        style: str = "menuTrigger",
        direction: Gtk.ArrowType = Gtk.ArrowType.RIGHT,
    ) -> None:
        super().__init__()
        self.actions: list[MenuAction] = []
        self.offset = 0  # Horizontal distance from the trigger. Read each time the menu opens.
        self.set_label("⋯")
        self.set_tooltip_text(title)
        self.get_accessible().set_name(title)
        self.get_style_context().add_class(style)
        self.set_direction(direction)
        # GTK disables a menu button for as long as it has no popup.
        self.set_sensitive(True)
        self.connect("unmap", self._dismiss)

    @cached_property
    def menu(self) -> Gtk.Menu:
        menu = Gtk.Menu()
        menu.set_valign(Gtk.Align.START)
        menu.set_reserve_toggle_size(False)
        menu.get_style_context().add_class("actionMenu")
        for action in self.actions:
            if action.destructive and menu.get_children():
                menu.append(Gtk.SeparatorMenuItem(visible=True))
            menu.append(self._item(action))
        self.set_popup(menu)
        return menu

    def do_toggled(self) -> None:
        if self.get_active():
            self.menu.set_property("rect-anchor-dx", self.offset)
        Gtk.MenuButton.do_toggled(self)

    def _dismiss(self, _: Gtk.Widget) -> None:
        # A live update can replace the row while its menu still has the grab.
        if self.get_active():
            self.menu.deactivate()

    def add_action(
        self, text: str, icon: glyphs.Glyph, callback: Callable[[], object], *, destructive: bool = False
    ) -> None:
        """Add every action before the menu first opens."""
        self.actions.append(MenuAction(text, icon, callback, destructive))

    def _item(self, action: MenuAction) -> Gtk.MenuItem:
        item = Gtk.MenuItem()
        if action.destructive:
            item.get_style_context().add_class("destructive")
        row = box(spacing=11)
        row.add(glyphs.Icon(action.icon, 16))
        row.add(label(action.text))
        item.add(row)
        item.get_accessible().set_name(action.text)
        item.connect("activate", lambda _: action.callback())
        item.show_all()
        return item


def picker(items: Iterable[tuple[str, str]]) -> Gtk.ComboBoxText:
    widget = Gtk.ComboBoxText()
    for key, text in items:
        widget.append(key, text)
    widget.set_active(0)
    return widget


def position_text(index: int, count: int) -> str:
    return f"{index + 1}/{count}" if count else ""


# Without Num Lock, the keypad navigates like the dedicated keys.
_KEYPAD = {
    Gdk.KEY_KP_Up: Gdk.KEY_Up,
    Gdk.KEY_KP_Down: Gdk.KEY_Down,
    Gdk.KEY_KP_Left: Gdk.KEY_Left,
    Gdk.KEY_KP_Right: Gdk.KEY_Right,
    Gdk.KEY_KP_Page_Up: Gdk.KEY_Page_Up,
    Gdk.KEY_KP_Page_Down: Gdk.KEY_Page_Down,
    Gdk.KEY_KP_Home: Gdk.KEY_Home,
    Gdk.KEY_KP_End: Gdk.KEY_End,
}


def navigation_key(key: int) -> int:
    return _KEYPAD.get(key, key)


def selection_index(
    key: int, index: int, count: int, page: int, focus: Gtk.Widget | None = None
) -> int | None:
    """Arrows wrap. Page and endpoint keys stop at the ends of the list."""
    key = navigation_key(key)
    if key in (Gdk.KEY_Home, Gdk.KEY_End):
        # Preserve text editing and the native minimum/maximum on sliders.
        if isinstance(focus, Gtk.Scale) or (isinstance(focus, Gtk.Entry) and focus.get_text()):
            return None
        return 0 if key == Gdk.KEY_Home else max(0, count - 1)
    if key in (Gdk.KEY_Down, Gdk.KEY_Up):
        step = 1 if key == Gdk.KEY_Down else -1
        return (index + step) % count if count else 0
    if key == Gdk.KEY_Page_Down:
        return min(index + page, max(0, count - 1))
    if key == Gdk.KEY_Page_Up:
        return max(0, index - page)
    return None


class Wheel:
    """Accumulate trackpad fractions and count each physical wheel notch once."""

    def __init__(self) -> None:
        self.delta = 0.0
        self.wheel_time: int | None = None

    def step(self, event: Gdk.EventScroll) -> int:
        if event.direction in (Gdk.ScrollDirection.UP, Gdk.ScrollDirection.DOWN):
            # GTK 3 may also deliver a smooth event for this wheel notch.
            self.wheel_time = event.time
            self.delta = 0.0
            return 1 if event.direction == Gdk.ScrollDirection.DOWN else -1
        if event.direction != Gdk.ScrollDirection.SMOOTH or event.time == self.wheel_time:
            return 0
        self.delta += event.delta_y
        step = int(self.delta)
        self.delta -= step
        return step
