"""The focused macOS application's menu bar, drawn here from structured data.

macOS keeps menus outside the windows. Whichever process owns a window serves
its menus: the bridge for a local application, the viewer for a remote one.
"""

from __future__ import annotations

import json
import logging
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from atowm.reading import Observable
from atowm.session import sway
from atowm.ui.bindings import Gdk, Gio, GLib, Gtk, Pango
from atowm.ui.widgets import label

# In the order macOS shows them.
MODIFIERS = {"function": "fn ", "control": "⌃", "option": "⌥", "shift": "⇧", "command": "⌘"}

type Reply = Callable[[tuple[Item, ...]], None]


@dataclass(frozen=True)
class Item:
    ident: int = 0
    title: str = ""
    enabled: bool = True
    submenu: bool = False
    mark: str = ""
    shortcut: str = ""

    @property
    def separator(self) -> bool:
        return not self.title

    @property
    def shape(self) -> tuple[str, bool, str]:
        """What a redraw depends on. Everything else changes in place."""
        return self.title, self.submenu, self.shortcut


def item(data: dict) -> Item:
    if data.get("separator"):
        return Item()
    held = data.get("modifiers", ())
    keys = "".join(symbol for name, symbol in MODIFIERS.items() if name in held)
    return Item(
        int(data["id"]),
        # Untitled items with a submenu exist. Never confuse them with separators.
        str(data["title"]) or "…",
        bool(data["enabled"]),
        bool(data["submenu"]),
        str(data.get("mark", "")),
        keys + str(data["key"]) if data.get("key") else "",
    )


class Channel:
    """JSON lines over any stream. Replies come in the order of the requests."""

    def __init__(
        self, stream: Gio.IOStream, changed: Callable[[], None], ended: Callable[[], None]
    ) -> None:
        self.stream, self.changed, self.ended = stream, changed, ended
        self.cancel = Gio.Cancellable()
        self.waiting: deque[Callable[[dict], None]] = deque()
        self.reader = Gio.DataInputStream.new(stream.get_input_stream())
        self.read()

    def request(self, reply: Callable[[dict], None], **message: object) -> None:
        if self.cancel.is_cancelled():
            return
        try:
            # Far smaller than any pipe or socket buffer.
            self.stream.get_output_stream().write_all((json.dumps(message) + "\n").encode(), None)
        except GLib.Error:
            self.fail()
            return
        self.waiting.append(reply)

    def read(self) -> None:
        self.reader.read_line_async(GLib.PRIORITY_DEFAULT, self.cancel, self.received)

    def received(self, reader: Gio.DataInputStream, result: Gio.AsyncResult) -> None:
        try:
            line, _ = reader.read_line_finish_utf8(result)
            if line is None:
                self.fail()
            elif (message := json.loads(line)).get("changed"):
                self.changed()
            elif self.waiting:
                self.waiting.popleft()(message)
        except GLib.Error:
            if not self.cancel.is_cancelled():
                self.fail()
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            logging.warning("Unexpected application menu: %s", error)
            self.close()
        if self.cancel.is_cancelled():
            # No read is pending anymore.
            self.stream.close(None)
        else:
            self.read()

    def fail(self) -> None:
        self.close()
        self.ended()

    def close(self) -> None:
        self.cancel.cancel()
        self.waiting.clear()


class MenuBar(Observable[tuple[Item, ...]]):
    """Follow the focused window. Windows without a menu bar publish an empty one."""

    def __init__(
        self, runtime: Path, failed: Callable[[str, str], object], *, permanent: bool = False
    ) -> None:
        super().__init__(())
        self.runtime, self.failed, self.permanent = runtime, failed, permanent
        self.window = self.pid = 0
        # The bar's row for menus. Focusing a window without any leaves it blank,
        # so that windows never move. Away from macOS, it lasts for as long as
        # some open window has menus.
        self.needed = Observable(permanent)
        self.owners: set[int] = set()
        self.channel: Channel | None = None
        self.connecting = Gio.Cancellable()

    def event(self, event: sway.Event) -> None:
        change = event.get("change")
        if window := event.get("container"):
            if change == "focus":
                self.focus(window)
            elif change == "close":
                if window["id"] == self.window:
                    self.focus(sway.Node())
                self.owners.discard(window["id"])
                self.needed.publish(self.permanent or bool(self.owners))
        elif change == "focus" and "current" in event and not event["current"].get("focus"):
            # An empty workspace reports no window of its own.
            self.focus(sway.Node())

    def focus(self, window: sway.Node) -> None:
        self.window = window.get("id", 0)
        pid = window.get("pid") or 0
        if pid == self.pid:
            self.own()
            return
        self.pid = pid
        self.connect()

    def connect(self) -> None:
        self.disconnect()
        path = self.runtime / f"menu-{self.pid}.sock"
        if not self.pid or not path.is_socket():
            self.publish(())
            return
        Gio.SocketClient().connect_async(
            Gio.UnixSocketAddress.new(str(path)), self.connecting, self.connected
        )

    def connected(self, client: Gio.SocketClient, result: Gio.AsyncResult) -> None:
        try:
            stream = client.connect_finish(result)
        except GLib.Error as error:
            if not error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED):
                self.publish(())
            return
        self.channel = Channel(stream, self.refresh, self.lost)
        self.refresh()

    def lost(self) -> None:
        # The application ended, or a remote one is out of reach for now.
        self.publish(())
        GLib.timeout_add_seconds(1, self.reconnect, self.channel)

    def reconnect(self, lost: Channel) -> None:
        if self.channel is lost:
            self.connect()

    def refresh(self) -> None:
        # The first item is the Apple menu, which belongs to macOS itself.
        self.request(lambda items: self.show(items[1:]))

    def show(self, items: tuple[Item, ...]) -> None:
        self.publish(items)
        self.own()

    def own(self) -> None:
        if self.window and self.current:
            self.owners.add(self.window)
            self.needed.publish(True)

    def request(self, reply: Reply, ident: int = 0) -> None:
        """Read one menu now. Applications enable and rename items as they open."""

        def received(message: dict) -> None:
            # A menu that disappeared meanwhile keeps whatever it last showed.
            if "items" in message:
                reply(tuple(item(data) for data in message["items"]))

        if self.channel:
            self.channel.request(received, op="menu", id=ident)

    def press(self, chosen: Item) -> None:
        def received(message: dict) -> None:
            if error := message.get("error"):
                self.failed(f"Could not choose {chosen.title}", str(error))

        if self.channel:
            self.channel.request(received, op="press", id=chosen.ident)

    def disconnect(self) -> None:
        self.connecting.cancel()
        self.connecting = Gio.Cancellable()
        if self.channel:
            self.channel.close()
            self.channel = None

    def stop(self) -> None:
        self.disconnect()
        self.listeners.clear()
        self.needed.listeners.clear()


class Menu(Gtk.Menu):
    """One menu, read again each time it opens."""

    def __init__(self, source: MenuBar) -> None:
        super().__init__()
        self.source = source
        self.items: tuple[Item, ...] = ()
        # Marks have a column of their own.
        self.set_reserve_toggle_size(False)
        self.get_style_context().add_class("appMenu")
        self.connect("map", lambda _: self.prepare())

    def load(self, ident: int) -> None:
        self.source.request(self.display, ident)

    def display(self, items: tuple[Item, ...]) -> None:
        # Keep the rows under the pointer when only their state changed.
        if [i.shape for i in items] != [i.shape for i in self.items]:
            for row in self.get_children():
                row.destroy()
            for each in items:
                self.append(
                    Gtk.SeparatorMenuItem(visible=True) if each.separator else Row(each, self.source)
                )
            if self.get_mapped():
                self.reposition()
                self.prepare()
        self.items = items
        for row, each in zip(self.get_children(), items, strict=True):
            if isinstance(row, Row):
                row.update(each)

    def prepare(self) -> None:
        """Read submenus ahead, so that they open at their full size."""
        for row in self.get_children():
            if isinstance(row, Row) and row.submenu:
                row.submenu.load(row.item.ident)


class Row(Gtk.MenuItem):
    def __init__(self, item: Item, source: MenuBar) -> None:
        super().__init__()
        self.item, self.source = item, source
        self.mark = label("", "mark")
        title = Gtk.Label(label=item.title, ellipsize=Pango.EllipsizeMode.MIDDLE, max_width_chars=48)
        content = Gtk.Box()
        content.add(self.mark)
        content.add(title)
        if item.shortcut:
            content.pack_end(label(item.shortcut, "shortcut"), False, False, 0)
        self.add(content)
        self.get_accessible().set_name(item.title)
        self.show_all()
        self.submenu = submenu = Menu(source) if item.submenu else None
        if submenu:
            self.set_submenu(submenu)
            self.connect("select", lambda _: submenu.load(self.item.ident))
        else:
            self.connect("activate", lambda _: source.press(self.item))

    def update(self, item: Item) -> None:
        self.item = item
        self.mark.set_text(item.mark)
        self.set_sensitive(item.enabled)


class AppMenus(Gtk.Fixed):
    """Every menu in a row, or a single button for all of them where space is short."""

    def __init__(self, source: MenuBar) -> None:
        super().__init__()
        self.source = source
        self.row, self.button = Gtk.MenuBar(), Gtk.MenuBar()
        for bar in (self.row, self.button):
            bar.show()
            self.add(bar)
        detach = source.subscribe(self.display)
        self.connect("destroy", lambda _: detach())

    def display(self, items: tuple[Item, ...]) -> None:
        for bar in (self.row, self.button):
            for old in bar.get_children():
                old.destroy()
        for each in items:
            self.row.append(self.title(each))
        if items:
            # macOS names the first menu after the application.
            combined = Menu(self.source)
            combined.display(items)
            entry = Gtk.MenuItem(label=items[0].title, submenu=combined)
            entry.show()
            self.button.append(entry)

    def title(self, item: Item) -> Gtk.MenuItem:
        menu = Menu(self.source)
        entry = Gtk.MenuItem(label=item.title, submenu=menu)
        # Fetch once ahead of time, so that opening shows it without a flash.
        menu.load(item.ident)
        entry.connect("select", lambda _: menu.load(item.ident))
        entry.show()
        return entry

    def do_get_preferred_width(self) -> tuple[int, int]:
        return self.button.get_preferred_width()[0], self.row.get_preferred_width()[1]

    def do_size_allocate(self, space: Gdk.Rectangle) -> None:
        self.set_allocation(space)
        fits = space.width >= self.row.get_preferred_width()[1]
        for bar, shown in ((self.row, fits), (self.button, not fits)):
            bar.set_child_visible(shown)
            if shown:
                bar.size_allocate(space)
