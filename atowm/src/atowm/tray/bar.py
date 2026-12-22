"""Application icons on one output, with a menu for those that do not fit."""

from __future__ import annotations

from atowm.keybindings import Keybindings
from atowm.reading import Reading, State, Unavailable
from atowm.session import outputs
from atowm.theme import BAR_HEIGHT
from atowm.tray.icon import SIZE, TrayIcon
from atowm.tray.item import Item, Look, Point
from atowm.tray.menu import AppMenu
from atowm.tray.watcher import Entry
from atowm.ui import glyphs
from atowm.ui.bindings import Gdk, GLib, Gtk, Layer
from atowm.ui.widgets import ActionList, Wheel, box, clipped_label

WIDTH = 30


class MenuTrigger(Gtk.Button):
    """Stay highlighted from the click until the menu closes."""

    def __init__(self, icon: Gtk.Widget) -> None:
        super().__init__()
        self.get_style_context().add_class("trayItem")
        self.set_can_focus(False)
        self.add(icon)
        self.menu: ActionList | None = None
        self.connect("unmap", lambda _: self.dismiss())

    def begin(self) -> ActionList:
        self.dismiss()
        self.menu = menu = ActionList()
        menu.attach_to_widget(self, None)
        menu.connect("hide", lambda _: self.dismiss(menu))
        self.set_state_flags(Gtk.StateFlags.CHECKED, False)
        return menu

    def popup(self, menu: ActionList, event: Gdk.Event | None) -> None:
        if menu is self.menu:
            menu.popup_at_widget(self, Gdk.Gravity.SOUTH_EAST, Gdk.Gravity.NORTH_EAST, event)

    def dismiss(self, menu: ActionList | None = None) -> None:
        if self.menu is None or (menu and menu is not self.menu):
            return
        menu, self.menu = self.menu, None
        self.unset_state_flags(Gtk.StateFlags.CHECKED)
        menu.popdown()
        # GTK hides the menu before it activates the chosen row.
        GLib.idle_add(menu.destroy)

    def position(self) -> Point:
        """The bottom center of the button in the layout of all outputs."""
        window = self.get_toplevel()
        x, y = self.translate_coordinates(window, self.get_allocated_width() // 2, 0) or (0, 0)
        monitor = Layer.get_monitor(window) if isinstance(window, Gtk.Window) else None
        origin = monitor.get_geometry() if monitor else Gdk.Rectangle()
        # The expanded rail pushes the bar in from the left, never from the right.
        right = origin.x + origin.width
        return right - window.get_allocated_width() + x, origin.y + y + self.get_allocated_height()


class TrayButton(MenuTrigger):
    def __init__(self, item: Item) -> None:
        self.icon = TrayIcon()
        super().__init__(self.icon)
        self.item = item
        self.pressed_at = 0
        self.wheel = Wheel()
        self.add_events(Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.SMOOTH_SCROLL_MASK)
        self.connect("button-press-event", self.press)
        self.connect("scroll-event", self.scroll)
        # Applications without a menu, and assistive technology.
        self.connect("clicked", lambda _: self.primary())

    def display(self, look: Look) -> None:
        self.look = look
        self.icon.display(look.icon, look.emblem)
        if self.get_tooltip_text() != look.tooltip:
            self.set_tooltip_text(look.tooltip)
        self.get_accessible().set_name(look.title)
        self.get_accessible().set_description("Needs attention" if look.attention else "")

    def press(self, _: Gtk.Widget, event: Gdk.EventButton) -> bool:
        if event.type != Gdk.EventType.BUTTON_PRESS:
            return True
        if event.button == Gdk.BUTTON_MIDDLE:
            self.item.activate_secondary(self.position())
        elif event.button == Gdk.BUTTON_SECONDARY:
            if self.look.menu:
                self.open(event)
            else:
                self.item.context_menu(self.position())
        elif event.button == Gdk.BUTTON_PRIMARY and self.look.menu:
            if self.menu is not None and self.doubled(event):
                # The menu is still loading.
                self.dismiss()
                self.activate_item()
            else:
                self.pressed_at = event.time
                self.open(event)
        else:
            return False
        return True

    def doubled(self, event: Gdk.EventButton) -> bool:
        interval = self.get_settings().get_property("gtk-double-click-time")
        return bool(self.pressed_at) and event.time - self.pressed_at <= interval

    def activate_item(self) -> None:
        self.pressed_at = 0
        if not self.look.only_menu:
            self.item.activate(self.position())

    def primary(self) -> None:
        if self.look.menu:
            self.open(None)
        else:
            self.item.activate(self.position())

    def open(self, event: Gdk.EventButton | None) -> None:
        trigger = event.copy() if event else None
        primary = event is None or event.button == Gdk.BUTTON_PRIMARY
        menu = self.begin()
        # The open menu holds the pointer grab, so it sees the second click.
        menu.connect("button-press-event", self.outside)

        # A dismissed menu is destroyed only once GTK is idle, and can still receive its reply.
        def done(rows: bool) -> None:
            if rows:
                self.popup(menu, trigger)
            elif menu is self.menu:
                self.dismiss(menu)
                if primary:
                    self.activate_item()

        def failed(message: str) -> None:
            if menu is self.menu:
                self.dismiss(menu)
                self.menu_failed(message)

        AppMenu(self.item, menu, done, failed)

    def menu_failed(self, message: str) -> None:
        self.item.report(f"Could not open the {self.look.title} menu", message)

    def outside(self, _: Gtk.Widget, event: Gdk.EventButton) -> bool:
        if (
            event.type == Gdk.EventType.BUTTON_PRESS
            and event.button == Gdk.BUTTON_PRIMARY
            and Gtk.get_event_widget(event) is self
            and self.doubled(event)
        ):
            self.dismiss()
            self.activate_item()
            return True
        return False

    def scroll(self, _: Gtk.Widget, event: Gdk.EventScroll) -> bool:
        if step := self.wheel.step(event):
            self.item.scroll(step)
        return True


class Overflow(MenuTrigger):
    """List applications by name. Each row opens the same menu as its icon."""

    def __init__(self, keys: Keybindings) -> None:
        super().__init__(glyphs.Icon(glyphs.CHEVRON))
        self.buttons: tuple[TrayButton, ...] = ()
        self.connect("button-press-event", self.press)
        self.connect("clicked", lambda _: self.open(None))
        self.set_tooltip_text(keys.hint("tray", "More applications"))
        self.get_accessible().set_name("More applications")

    def display(self, buttons: tuple[TrayButton, ...]) -> None:
        if buttons != self.buttons:
            self.dismiss()
        self.buttons = buttons

    def press(self, _: Gtk.Widget, event: Gdk.EventButton) -> bool:
        if event.type != Gdk.EventType.BUTTON_PRESS or event.button != Gdk.BUTTON_PRIMARY:
            return False
        self.open(event)
        return True

    def open(self, event: Gdk.EventButton | None) -> None:
        menu = self.begin()
        for button in self.buttons:
            menu.append(self.row(button))
        self.popup(menu, event)

    def row(self, button: TrayButton) -> Gtk.MenuItem:
        look = button.look
        content = box(spacing=11)
        icon = TrayIcon(SIZE)
        icon.display(look.icon, look.emblem)
        content.add(icon)
        content.pack_start(clipped_label(look.title, "menuLabel", 26), True, True, 0)
        row = Gtk.MenuItem()
        row.add(content)
        row.get_accessible().set_name(look.title)
        if look.menu:
            submenu = ActionList()
            message = Gtk.MenuItem(label="Checking…", sensitive=False, visible=True)
            submenu.append(message)
            row.set_submenu(submenu)

            def done(rows: bool) -> None:
                if not rows:
                    submenu.append(Gtk.MenuItem(label="Empty menu", sensitive=False, visible=True))

            def failed(reason: str) -> None:
                message.set_label("Menu unavailable")
                if submenu.get_mapped():
                    button.menu_failed(reason)

            def load(_: Gtk.Widget) -> None:
                row.disconnect(selected)
                AppMenu(button.item, submenu, done, failed)

            # GTK waits a moment before it opens a submenu, so the rows are usually ready.
            selected = row.connect("select", load)
        else:
            row.connect("activate", lambda _: button.item.activate(self.position()))
        row.show_all()
        return row


class KeyboardList(Gtk.Window):
    """Open the list of every application from a shortcut, at the same place as the icons.

    Only a surface with keyboard focus can open a menu without a click. The bar never takes
    focus, so an invisible strip in front of it does, for as long as the menu is open.
    """

    def __init__(self, area: TrayArea) -> None:
        super().__init__(title="Tray icons", decorated=False)
        bar = area.get_toplevel()
        assert isinstance(bar, Gtk.Window)
        self.set_visual(self.get_screen().get_rgba_visual())
        self.get_style_context().add_class("topbar")
        self.set_opacity(0)
        self.set_size_request(-1, BAR_HEIGHT)
        Layer.init_for_window(self)
        Layer.set_namespace(self, "atowm-tray")
        outputs.place(self, Layer.get_monitor(bar))
        Layer.set_layer(self, Layer.Layer.OVERLAY)
        Layer.set_keyboard_mode(self, Layer.KeyboardMode.EXCLUSIVE)
        Layer.set_exclusive_zone(self, -1)
        for edge in (Layer.Edge.LEFT, Layer.Edge.RIGHT, Layer.Edge.TOP):
            Layer.set_anchor(self, edge, True)
        self.list = Overflow(area.keys)
        self.list.display(tuple(area.buttons.values()))
        self.list.set_halign(Gtk.Align.END)
        edge, _ = area.translate_coordinates(bar, area.get_allocated_width(), 0) or (0, 0)
        self.list.set_margin_end(bar.get_allocated_width() - edge)
        self.add(self.list)
        self.focused = self.connect("notify::is-active", self.open)
        self.show_all()

    def open(self, *_: object) -> None:
        self.disconnect(self.focused)
        self.list.open(None)
        if menu := self.list.menu:
            menu.connect("hide", lambda _: self.close())
            menu.select_first(False)

    def close(self) -> None:
        self.list.dismiss()
        # The chosen row still needs its place on screen after the menu hides.
        GLib.idle_add(self.destroy)


class TrayArea(Gtk.Box):
    """Fill from the right in registration order, up to the limit and the space left in the bar.

    The minimum is one button, so other sections keep their full size first.
    """

    def __init__(self, keys: Keybindings, limit: int | None) -> None:
        super().__init__()
        self.keys = keys
        self.limit = limit
        self.buttons: dict[Item, TrayButton] = {}
        self.keyboard: KeyboardList | None = None
        self.connect("unmap", lambda _: self.close())
        self.overflow = Overflow(keys)
        self.overflow.show_all()
        self.add(self.overflow)
        self.set_no_show_all(True)

    def bind(self, tray: State[tuple[Entry, ...]]) -> None:
        detach = tray.subscribe(self.display)
        self.connect("destroy", lambda _: detach())

    def display(self, reading: Reading[tuple[Entry, ...]]) -> None:
        entries = () if isinstance(reading, Unavailable) else reading.value
        shown = {entry.item: entry.look for entry in entries if entry.look.visible}
        for item in self.buttons.keys() - shown.keys():
            self.buttons.pop(item).destroy()
        old = tuple(self.buttons)
        for item, look in shown.items():
            button = self.buttons.get(item)
            if button is None:
                button = TrayButton(item)
                button.display(look)
                button.show_all()
                self.add(button)
            elif look is not button.look:
                button.display(look)
            self.buttons[item] = button
        self.buttons = {item: self.buttons[item] for item in shown}
        self.set_visible(bool(self.buttons))
        if tuple(self.buttons) != old:
            self.queue_resize()
        kept = self.buttons.values()
        for menu in (self.overflow, *((self.keyboard.list,) if self.keyboard else ())):
            menu.display(tuple(button for button in menu.buttons if button in kept))

    def open(self) -> None:
        """List every application, shown or hidden, for the keyboard."""

        def closed(_: Gtk.Widget) -> None:
            self.keyboard = None

        self.keyboard = KeyboardList(self)
        self.keyboard.connect("destroy", closed)

    @property
    def is_open(self) -> bool:
        return self.keyboard is not None or any(
            trigger.menu for trigger in (self.overflow, *self.buttons.values())
        )

    def close(self) -> None:
        if self.keyboard:
            self.keyboard.close()
        for trigger in (self.overflow, *self.buttons.values()):
            trigger.dismiss()

    def do_get_preferred_width(self) -> tuple[int, int]:
        count = len(self.buttons)
        if self.limit is not None and count > self.limit:
            count = self.limit + 1  # One more for the menu.
        return (WIDTH, WIDTH * count) if count else (0, 0)

    def do_get_preferred_width_for_height(self, height: int) -> tuple[int, int]:
        return self.do_get_preferred_width()

    def do_size_allocate(self, area: Gdk.Rectangle) -> None:
        # GTK also tracks the area of the box itself. Its children are placed below.
        Gtk.Box.do_size_allocate(self, area)
        buttons = tuple(self.buttons.values())
        fits = area.width // WIDTH
        limit = len(buttons) if self.limit is None else self.limit
        count = len(buttons) if len(buttons) <= min(fits, limit) else max(0, min(fits - 1, limit))
        hidden = buttons[count:]
        right = area.x + area.width
        for index, button in enumerate(buttons):
            button.set_child_visible(index < count)
        self.overflow.set_child_visible(bool(hidden))
        for button in (*buttons[:count], *((self.overflow,) if hidden else ())):
            right -= WIDTH
            place = Gdk.Rectangle()
            place.x, place.y, place.width, place.height = right, area.y, WIDTH, area.height
            button.size_allocate(place)
        if self.overflow.buttons != hidden:
            self.overflow.display(hidden)
