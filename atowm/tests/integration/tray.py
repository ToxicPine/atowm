"""Applications register status icons over D-Bus and receive real pointer input."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from atowm.environment import Environment
from atowm.reading import Absent
from atowm.session import sway
from atowm.session.launcher import Launcher
from atowm.session.shell import Shell
from atowm.theme import load_theme
from atowm.tray import item, watcher
from atowm.tray.bar import WIDTH, MenuTrigger, TrayArea, TrayButton
from atowm.tray.icon import Artwork, Source
from atowm.tray.item import INTERFACE, MENU
from atowm.tray.menu import Row
from atowm.ui.bindings import Gio, GLib, Gtk
from desktop import check_dividers, input_devices, keys, pump, scroll_down

ITEM = f"""
<node><interface name="{INTERFACE}">
  <method name="Activate"><arg type="i"/><arg type="i"/></method>
  <method name="SecondaryActivate"><arg type="i"/><arg type="i"/></method>
  <method name="ContextMenu"><arg type="i"/><arg type="i"/></method>
  <method name="Scroll"><arg type="i"/><arg type="s"/></method>
  <property name="Id" type="s" access="read"/>
  <property name="Title" type="s" access="read"/>
  <property name="Status" type="s" access="read"/>
  <property name="IconName" type="s" access="read"/>
  <property name="IconThemePath" type="s" access="read"/>
  <property name="IconPixmap" type="a(iiay)" access="read"/>
  <property name="Menu" type="o" access="read"/>
</interface></node>
"""
LAYOUT = f"""
<node><interface name="{MENU}">
  <method name="AboutToShow"><arg type="i"/><arg type="b" direction="out"/></method>
  <method name="Event"><arg type="i"/><arg type="s"/><arg type="v"/><arg type="u"/></method>
  <method name="GetLayout">
    <arg type="i"/><arg type="i"/><arg type="as"/>
    <arg type="u" direction="out"/><arg type="(ia{{sv}}av)" direction="out"/>
  </method>
</interface></node>
"""
RED = b"\xff\xff\x00\x00" * 16 * 16


def entry(ident: int, *children: GLib.Variant, **properties: GLib.Variant) -> GLib.Variant:
    named = {key.replace("_", "-"): value for key, value in properties.items()}
    return GLib.Variant("(ia{sv}av)", (ident, named, children))


def words(label: str) -> GLib.Variant:
    return GLib.Variant("s", label)


@dataclass
class App:
    """One application on its own bus connection, so closing it looks like an exit."""

    name: str
    icon: str = ""
    folder: str = ""
    status: str = "Active"
    menu: tuple[GLib.Variant, ...] = ()
    broken: bool = False
    calls: list[tuple[object, ...]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.bus = Gio.DBusConnection.new_for_address_sync(
            os.environ["DBUS_SESSION_BUS_ADDRESS"],
            Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
            | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
        )
        item, menu = (Gio.DBusNodeInfo.new_for_xml(xml).interfaces[0] for xml in (ITEM, LAYOUT))
        self.bus.register_object(watcher.ITEM_PATH, item, self.call, self.read, None)
        self.bus.register_object("/Menu", menu, self.call, None, None)

    def read(self, _bus: object, _sender: str, _path: str, _interface: str, name: str) -> GLib.Variant:
        return {
            "Id": words(self.name),
            "Title": words(self.name),
            "Status": words(self.status),
            "IconName": words(self.icon),
            "IconThemePath": words(self.folder),
            "IconPixmap": GLib.Variant("a(iiay)", [(16, 16, RED)]),
            "Menu": GLib.Variant("o", "/Menu" if self.menu else "/NO_DBUSMENU"),
        }[name]

    def call(
        self,
        _bus: object,
        _sender: str,
        _path: str,
        _interface: str,
        method: str,
        args: GLib.Variant,
        invocation: Gio.DBusMethodInvocation,
    ) -> None:
        result = None
        if method == "GetLayout":
            result = GLib.Variant.new_tuple(GLib.Variant("u", 1), entry(0, *self.menu))
        elif method == "AboutToShow":
            result = GLib.Variant("(b)", (False,))
        elif method == "Event":
            self.calls.append(args.unpack()[:2])
            if self.broken:
                invocation.return_dbus_error("org.example.Broken", "Cannot do that")
                return
        else:
            self.calls.append((method, *args.unpack()))
        invocation.return_value(result)

    def register(self, service: str = "") -> None:
        self.bus.call(
            watcher.NAME,
            watcher.PATH,
            watcher.NAME,
            "RegisterStatusNotifierItem",
            GLib.Variant("(s)", (service or self.bus.get_unique_name(),)),
            None,
            Gio.DBusCallFlags.NONE,
            -1,
            None,
            None,
        )

    def emit(self, signal: str, interface: str = INTERFACE, args: GLib.Variant | None = None) -> None:
        path = "/Menu" if interface == MENU else watcher.ITEM_PATH
        self.bus.emit_signal(None, path, interface, signal, args)


def move(widget: Gtk.Widget) -> None:
    center = widget.get_allocated_width() // 2, widget.get_allocated_height() // 2
    point = widget.translate_coordinates(widget.get_toplevel(), *center)
    assert point is not None
    sway.command(f"seat seat0 cursor set {point[0]} {point[1]}")
    pump(lambda: widget.get_state_flags() & Gtk.StateFlags.PRELIGHT, "Missed tray hover")


def press(button: str = "button1") -> None:
    sway.command(f"seat seat0 cursor press {button}")
    sway.command(f"seat seat0 cursor release {button}")


def open_menu(trigger: MenuTrigger) -> Gtk.Menu:
    move(trigger)
    press()
    pump(lambda: trigger.menu is not None and trigger.menu.get_mapped(), "Tray menu did not open")
    assert trigger.menu is not None
    assert trigger.get_state_flags() & Gtk.StateFlags.CHECKED
    return trigger.menu


def close(trigger: MenuTrigger) -> None:
    trigger.dismiss()
    pump(lambda: not trigger.get_state_flags() & Gtk.StateFlags.CHECKED, "Tray button still pressed")
    # The next click must not count as the second of a double click.
    if isinstance(trigger, TrayButton):
        trigger.pressed_at = 0


def captions(menu: Gtk.Menu) -> list[str]:
    return [row.caption.get_text() if isinstance(row, Row) else "-" for row in menu.get_children()]


def exercise_files(app: App, button: TrayButton) -> None:
    """A file that hangs or fails must not hold up the desktop or the application's other icons."""
    ready = Event()
    load = Source.load
    loaded: list[str] = []

    def wait(source: Source, theme: str) -> Artwork:
        loaded.append(source.name)
        if source.name == "broken":
            raise RecursionError
        if source.name != "sync":
            assert ready.wait(30)
        return load(source, theme)

    with (
        TemporaryDirectory() as folder,
        patch.object(Source, "load", wait),
        patch.object(item, "FILE_MS", 20),
    ):
        Path(folder, "sync-symbolic.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"><path d="M2 2h12v12H2z"/></svg>'
        )
        app.icon, app.folder = "audio-volume-high", folder
        app.emit("NewIcon")
        pump(lambda: button.look.icon.name == "audio-volume-high-symbolic", "No icon while waiting")
        for name in ("sync", "broken", "sync"):
            app.icon = name
            app.emit("NewIcon")
            # The application's own image stands in for the broken file.
            symbolic = name == "sync"
            pump(lambda s=symbolic: button.look.icon.pixmaps and button.look.icon.symbolic == s, name)
        pump(lambda: button.icon.image.mask is not None, "Icon file was not tinted")
        # Only a change to the icon is worth reading its file again.
        app.name, count = "Renamed", len(loaded)
        app.emit("NewTitle")
        pump(lambda: button.look.title == "Renamed", "Missed a new title")
        assert len(loaded) == count
        app.name = "Chat"
        app.emit("NewTitle")
        Path(folder, "late-symbolic.svg").write_bytes(Path(folder, "sync-symbolic.svg").read_bytes())
        app.icon = "late"
        app.emit("NewIcon")
        pump(lambda: not button.look.icon.symbolic, "Kept the old icon")
        ready.set()
        pump(lambda: button.look.icon.symbolic, "Missed the icon once its file was ready")


def exercise_keyboard(shell: Shell, area: TrayArea) -> None:
    """The shortcut opens the list even if the user has not touched the shell since login."""

    def toggle() -> None:
        keys("-M", "logo", "-k", "y", "-m", "logo")

    toggle()
    pump(lambda: area.keyboard and area.keyboard.list.menu, "Shortcut did not open the tray")
    assert area.keyboard and (menu := area.keyboard.list.menu)
    (row,) = menu.get_children()
    assert isinstance(row, Gtk.MenuItem) and menu.get_selected_item() is row
    rows = row.get_submenu()
    assert isinstance(rows, Gtk.Menu)
    pump(lambda: isinstance(rows.get_children()[0], Row), "Application menu is missing")
    # The compositor would have closed the menu by now if it had refused it.
    assert menu.get_mapped()
    toggle()
    pump(lambda: not area.is_open, "Shortcut did not close the tray")
    toggle()
    pump(lambda: area.keyboard and area.keyboard.list.menu, "Shortcut did not open the tray again")
    keys("-M", "logo", "-k", "d", "-m", "logo")
    pump(lambda: isinstance(shell.prompt, Launcher) and shell.prompt.window.is_active(), "No launcher")
    assert not area.is_open and shell.prompt
    shell.prompt.dismiss()
    pump(lambda: shell.prompt is None, "Launcher did not close")


def exercise_menu(app: App, button: TrayButton, reports: list[str]) -> None:
    menu = open_menu(button)
    assert captions(menu) == ["Open", "-", "Pause", "Recent"], captions(menu)
    opened, _, pause, recent = menu.get_children()
    assert isinstance(pause, Row) and pause.tick and pause.tick.get_opacity() == 1 and pause.image
    assert isinstance(recent, Row) and recent.submenu is not None
    assert captions(recent.submenu) == ["report_final.txt"]
    # Every row has one color, whatever button or highlighted row contains it.
    menu.select_item(recent)
    (report,) = recent.submenu.get_children()
    assert isinstance(report, Row)
    pump(lambda: recent.get_state_flags() & Gtk.StateFlags.PRELIGHT, "Submenu row not highlighted")
    colors = {
        widget.get_style_context().get_color(widget.get_state_flags()).to_string()
        for widget in (pause.caption, pause.tick, pause.image, report.caption)
    }
    assert len(colors) == 1, colors
    # A live change must keep the rows, and with them the user's highlight.
    menu.select_item(opened)
    app.menu = (
        entry(1, label=words("_Open window")),
        *app.menu[1:],
    )
    app.emit("LayoutUpdated", MENU, GLib.Variant("(ui)", (2, 0)))
    pump(lambda: captions(menu)[0] == "Open window", "Missed a change in the open menu")
    assert menu.get_children()[0] is opened and menu.get_selected_item() is opened
    app.calls.clear()
    menu.activate_item(opened, True)
    pump(lambda: (0, "closed") in app.calls, "Menu did not close")
    # Some applications discard their rows on close, so the click must arrive first.
    assert app.calls == [(1, "clicked"), (0, "closed")]
    assert not button.get_state_flags() & Gtk.StateFlags.CHECKED
    button.pressed_at = 0
    menu = open_menu(button)
    recent = menu.get_children()[-1]
    assert isinstance(recent, Row) and recent.submenu is not None
    menu.select_item(recent)
    pump(lambda: (6, "opened") in app.calls, "Submenu did not open")
    app.calls.clear()
    app.broken = True
    recent.submenu.activate_item(recent.submenu.get_children()[0], True)
    pump(lambda: (0, "closed") in app.calls, "Menu did not close")
    assert app.calls == [(7, "clicked"), (6, "closed"), (0, "closed")], app.calls
    # Only the click matters to the user, and its failure outlives the menu.
    pump(lambda: reports, "A failed menu action was silent")
    assert reports == ["Chat did not respond"], reports
    app.broken = False

    app.calls.clear()
    button.pressed_at = 0
    move(button)
    press()
    press()
    pump(lambda: any(call[0] == "Activate" for call in app.calls), "Double click did not activate")
    pump(lambda: button.menu is None, "Menu stayed open after a double click")
    press("button2")
    pump(lambda: any(call[0] == "SecondaryActivate" for call in app.calls), "Middle click was lost")
    scroll_down(button)
    pump(lambda: ("Scroll", 1, "vertical") in app.calls, "Scroll was lost")


def exercise_focus(app: App, button: TrayButton, tray: watcher.Tray) -> None:
    """Sway only marks a window that asks for focus. A click on its icon must raise it."""

    def focused() -> str:
        return sway.focus_path(sway.query("get_tree"))[-1].get("name") or ""

    windows = [Gtk.Window(title=title) for title in ("Behind", "Front")]
    for window in windows:
        window.show_all()
        pump(lambda w=window: focused() == w.get_title(), "Window did not open")
    tray.used = (0, 0.0)  # Forget the earlier clicks.
    sway.command('[title="Behind"] urgent enable')
    pump(
        lambda: any(node.get("urgent") for node in sway.windows(sway.query("get_tree"))),
        "Window did not ask for attention",
    )
    settle = GLib.get_monotonic_time() + 200_000
    pump(lambda: GLib.get_monotonic_time() > settle, "")
    assert focused() == "Front"
    sway.command('[title="Behind"] urgent disable')
    app.calls.clear()
    move(button)
    press("button2")
    pump(lambda: app.calls, "Middle click was lost")
    sway.command('[title="Behind"] urgent enable')
    pump(lambda: focused() == "Behind", "Tray click did not raise the window")
    for window in windows:
        window.destroy()
    # Flatpak gives an application's windows and bus connection different processes.
    tray.expect(1)
    assert not tray.raises(os.getpid())
    with patch.object(watcher, "sandbox", lambda _: "instance"):
        assert tray.raises(os.getpid())


def exercise_overflow(area: TrayArea, apps: list[App]) -> None:
    bar = area.get_toplevel()
    count = len(area.buttons)
    assert count > 3 and not area.overflow.get_child_visible()
    row = area.get_parent()
    assert isinstance(row, Gtk.Box)
    fixed = [w for w in row.get_children() if w is not area and w.get_visible()]

    def resize(width: int) -> int:
        sway.command(f"output HEADLESS-1 mode --custom {width}x900@60Hz")
        pump(lambda: bar.get_allocated_width() == width, f"Bar did not resize to {width}")
        shown = [b for b in area.buttons.values() if b.get_child_visible()]
        hidden = area.overflow.buttons
        assert (*shown, *hidden) == tuple(area.buttons.values())
        assert area.overflow.get_child_visible() == bool(hidden)
        assert area.get_allocated_width() >= WIDTH * (len(shown) + bool(hidden))
        assert all(w.get_allocated_width() >= w.get_preferred_width()[0] for w in fixed)
        return len(shown)

    # The same width shows the same icons, whichever way the bar was resized.
    narrower = [resize(width) for width in (580, 516, 444, 380)]
    wider = [resize(width) for width in (444, 516, 580)]
    assert wider == narrower[-2::-1], (narrower, wider)

    assert resize(380) < count
    menu = open_menu(area.overflow)
    hidden = area.overflow.buttons
    assert len(menu.get_children()) == len(hidden)
    choice = menu.get_children()[next(i for i, b in enumerate(hidden) if b.look.menu)]
    assert isinstance(choice, Gtk.MenuItem)
    submenu = choice.get_submenu()
    assert isinstance(submenu, Gtk.Menu)
    # Only the highlighted application hears that its menu opened.
    assert not any((0, "opened") in app.calls for app in apps)
    menu.select_item(choice)
    pump(lambda: isinstance(submenu.get_children()[0], Row), "Hidden menu is missing")
    assert sum((0, "opened") in app.calls for app in apps) == 1
    # The list must not offer an application that has exited.
    apps.pop().bus.close_sync()
    pump(lambda: area.overflow.menu is None, "Overflow kept a closed application")
    assert len(area.buttons) == count - 1
    assert resize(1440) == count - 1
    area.limit = count - 2
    area.queue_resize()
    # The menu button does not count as one of the icons.
    pump(lambda: len(area.overflow.buttons) == 1, "Showed more icons than the limit")
    assert area.get_preferred_width()[1] == (count - 1) * WIDTH
    area.limit = None
    area.queue_resize()
    pump(lambda: not area.overflow.buttons, "Kept the limit")


@contextmanager
def another_tray() -> Iterator[None]:
    bus = App("Another tray").bus
    flags = GLib.Variant("(su)", (watcher.NAME, 4))  # DO_NOT_QUEUE
    bus.call_sync(
        "org.freedesktop.DBus",
        "/",
        "org.freedesktop.DBus",
        "RequestName",
        flags,
        None,
        Gio.DBusCallFlags.NONE,
        -1,
        None,
    )
    try:
        yield
    finally:
        bus.close_sync()


def exercise(environment: Environment) -> None:
    with another_tray():
        shell = Shell(environment.runtime, environment)
        tray = shell.system.tray
        assert tray is not None
        pump(lambda: isinstance(tray.current, Absent), "Displaced another tray")
    try:
        (bar,) = shell.bars.views.values()
        area = bar.tray
        assert area is not None
        pump(lambda: not isinstance(tray.current, Absent), "Did not take over from the other tray")
        assert not area.get_visible()
        check_dividers(bar)

        chat = App("Chat", "audio-volume-muted")
        chat.menu = (
            entry(1, label=words("_Open")),
            entry(2, type=words("separator")),
            entry(3, visible=GLib.Variant("b", False), label=words("Hidden")),
            entry(4, type=words("separator")),
            entry(
                5,
                label=words("Pause"),
                icon_name=words("audio-volume-muted"),
                toggle_type=words("checkmark"),
                toggle_state=GLib.Variant("i", 1),
            ),
            entry(6, entry(7, label=words("report__final.txt")), label=words("Recent")),
        )
        chat.register()
        pump(lambda: len(area.buttons) == 1 and area.get_mapped(), "Icon did not appear")
        check_dividers(bar)
        (button,) = area.buttons.values()
        # The theme has a symbolic version, which GTK tints like the other controls.
        assert button.look.icon.name == "audio-volume-muted-symbolic"
        chat.icon, chat.status = "missing-from-every-theme", "NeedsAttention"
        chat.emit("NewIcon")
        chat.emit("NewStatus")
        pump(lambda: button.look.attention, "Missed a status change")
        assert button.look.icon.pixmaps[0].data == RED and not button.look.icon.name

        exercise_files(chat, button)

        with input_devices():
            exercise_keyboard(shell, area)
            reports: list[str] = []
            with patch.object(button.item, "report", lambda title, _: reports.append(title)):
                exercise_menu(chat, button, reports)
            exercise_focus(chat, button, tray)
            apps = [App(f"App {i}") for i in range(5)]
            for index, app in enumerate(apps):
                # Without a menu, a click goes straight to the application.
                if index:
                    app.menu = chat.menu
                app.register(watcher.ITEM_PATH if index % 2 else "")
            pump(lambda: len(area.buttons) == 6, "Icons did not appear")
            plain = next(b for b in area.buttons.values() if b.look.title == "App 0")
            pump(plain.get_mapped, "Icon did not appear")
            move(plain)
            press()
            pump(lambda: apps[0].calls and apps[0].calls[0][0] == "Activate", "Click did not activate")
            exercise_overflow(area, apps)

            # An exit closes its menu. Idle applications ask to be hidden.
            open_menu(button)
            chat.bus.close_sync()
            pump(lambda: len(area.buttons) == len(apps), "Icon outlived its application")
            for app in apps:
                app.status = "Passive"
                app.emit("NewStatus")
            pump(lambda: not area.get_visible(), "Idle icons stayed visible")
            check_dividers(bar)
        print("Tray registration, icons, menus, clicks, focus, overflow, exit and handover passed")
    finally:
        shell.shutdown()


load_theme()
environment = Environment.read()
sway.use(environment.compositor)
exercise(environment)
