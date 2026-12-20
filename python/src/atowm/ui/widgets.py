"""Shared GTK controls and the independent display launcher."""

from __future__ import annotations

import shlex
from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING

from atowm.model import Task, Tile
from atowm.ui.bindings import Gdk, Gtk, Pango

if TYPE_CHECKING:
    from atowm.scopes.agent import AgentWindow


def box(vertical: bool = False, spacing: int = 0, style: str | None = None) -> Gtk.Box:
    w = Gtk.Box(
        orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL, spacing=spacing
    )
    if style:
        w.get_style_context().add_class(style)
    return w


def label(text: str, style: str | None = None, limit: int | None = None) -> Gtk.Label:
    w = Gtk.Label(label=text, xalign=0)
    if style:
        w.get_style_context().add_class(style)
    if limit:
        w.set_ellipsize(Pango.EllipsizeMode.END)
        w.set_max_width_chars(limit)
        w.set_tooltip_text(text)
    return w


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


def clipped_label(text: str, style: str, limit: int) -> Gtk.Label:
    """Show the full text on hover only when the label is ellipsized."""
    widget = label(text, style, limit)
    widget.set_tooltip_text(None)
    widget.set_has_tooltip(True)
    widget.connect("query-tooltip", _show_truncated)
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
    w = Gtk.Button(label=text)
    if tip:
        w.set_tooltip_text(tip)
    if style:
        w.get_style_context().add_class(style)
    w.connect("clicked", callback)
    return w


def menu(anchor: Gtk.Widget, items: Iterable[tuple[str, Callable[[], None]]]) -> None:
    popup = Gtk.Menu()
    for text, callback in items:
        item = Gtk.MenuItem(label=text)
        item.connect("activate", lambda _, f=callback: f())
        popup.append(item)
    popup.show_all()
    popup.popup_at_widget(anchor, Gdk.Gravity.SOUTH_WEST, Gdk.Gravity.NORTH_WEST, None)


def picker(items: Iterable[tuple[str, str]]) -> Gtk.ComboBoxText:
    w = Gtk.ComboBoxText()
    for key, text in items:
        w.append(key, text)
    w.set_active(0)
    return w


def form(anchor: Gtk.Widget, title: str) -> tuple[Gtk.Popover, Gtk.Box]:
    popup = Gtk.Popover.new(anchor)
    body = box(True, 9, "form")
    body.set_size_request(350, -1)
    body.add(label(title, "heading"))
    popup.add(body)
    popup.connect("closed", lambda p: p.destroy())
    return popup, body


def launcher(ui: AgentWindow, anchor: Gtk.Widget, task: Task, tile: Tile, axis: str | None) -> None:
    pop, body = form(anchor, "New tab" if not axis else "Split tile")
    entry = Gtk.Entry(text="foot")
    body.add(label("Application and arguments", "muted"))
    body.add(entry)
    scope = picker([("tile", "Control this tile"), ("workspace", "Control workspace")])
    body.add(scope)
    error = label("", "attention")
    body.add(error)

    def launch(_: Gtk.Widget) -> None:
        try:
            argv = shlex.split(entry.get_text())
            if not argv:
                raise ValueError("Enter an application command")
            ui.launch(task, tile, argv, axis, workspace=scope.get_active_id() == "workspace")
            pop.popdown()
        except ValueError as e:
            error.set_text(str(e))

    entry.connect("activate", launch)
    body.add(button("Launch", launch, style="primary"))
    pop.show_all()
    entry.grab_focus()
    entry.select_region(0, -1)
