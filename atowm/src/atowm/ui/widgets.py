"""Shared GTK controls and list navigation."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from html import escape

from atowm.theme import COLORS
from atowm.ui.bindings import Gdk, Gtk, Pango

LINE_GAP = 4
BODY_LINE = 18 + LINE_GAP
_body_attributes = Pango.AttrList()
_body_attributes.insert(Pango.attr_line_height_new_absolute(BODY_LINE * Pango.SCALE))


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


def wrap_body(text: Gtk.Label) -> None:
    """Match wrapped prose to the baseline spacing of separate text lines."""
    text.set_single_line_mode(False)
    text.set_line_wrap(True)
    text.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    text.set_attributes(_body_attributes)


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


def _show_truncated(text: Gtk.Label, _x: int, _y: int, _keyboard: bool, tooltip: Gtk.Tooltip) -> bool:
    if not text.get_layout().is_ellipsized():
        return False
    tooltip.set_text(text.get_text())
    return True


class KeyHints(Gtk.Label):
    """Keep the footer on one baseline, with one em inside a pair and two between pairs."""

    def __init__(self, *bindings: tuple[str, str], clip: bool = False) -> None:
        super().__init__(xalign=0)
        self.get_style_context().add_class("keys")
        if clip:
            self.set_ellipsize(Pango.EllipsizeMode.END)
            self.set_max_width_chars(1)
            self.set_has_tooltip(True)
            self.connect("query-tooltip", _show_truncated)
        self.set_hints(*bindings)

    def set_hints(self, *bindings: tuple[str, str]) -> None:
        color = COLORS["glassHighlight"]
        pairs = (
            f'<span foreground="{color}">{escape(keys)}</span>\u2003{escape(action)}'
            for keys, action in bindings
        )
        markup = "\u2003\u2003".join(pairs)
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
        widget.connect("query-tooltip", _show_truncated)
    else:
        tooltip_target.set_has_tooltip(True)
        tooltip_target.connect_object("query-tooltip", _show_truncated, widget)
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


def menu(anchor: Gtk.Widget, items: Iterable[tuple[str, Callable[[], object]]]) -> None:
    popup = Gtk.Menu()
    for text, callback in items:
        item = Gtk.MenuItem(label=text)
        item.connect("activate", lambda _, f=callback: f())
        popup.append(item)
    popup.show_all()
    popup.popup_at_widget(anchor, Gdk.Gravity.SOUTH_WEST, Gdk.Gravity.NORTH_WEST, None)


def picker(items: Iterable[tuple[str, str]]) -> Gtk.ComboBoxText:
    widget = Gtk.ComboBoxText()
    for key, text in items:
        widget.append(key, text)
    widget.set_active(0)
    return widget


def position_text(index: int, count: int) -> str:
    return f"{index + 1}/{count}" if count else ""


def selection_index(key: int, index: int, count: int, page: int) -> int | None:
    """Arrow keys wrap. Page keys stop at the ends of the list."""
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
