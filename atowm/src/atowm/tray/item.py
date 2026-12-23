"""One application's status item, kept current by its own change signals."""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from html import unescape

from atowm.status.dbus import PROPERTIES
from atowm.status.device import Report
from atowm.tray.icon import Artwork, Source, pixmaps
from atowm.tray.peer import GONE, Peer, Refresh, is_error, lookup, text
from atowm.ui.bindings import Gdk, Gio, GLib, Gtk

INTERFACE = "org.kde.StatusNotifierItem"
MENU = "com.canonical.dbusmenu"
DBUS = "org.freedesktop.DBus"
# An application can register its item shortly before it exports the object.
ATTEMPTS = 3
# Applications announce the icon, title and tooltip separately, and can animate them.
REFRESH_MS = 50
# Wait this long for an icon file before showing the next best icon.
FILE_MS = 200
# Files that one application can leave unanswered before no more are tried.
MAX_SEARCHES = 4

type Point = tuple[int, int]


def plain(markup: str) -> str:
    """Tooltips allow a little HTML. Never render an application's markup."""
    lines = re.sub(r"<br\s*/?>", "\n", markup)
    return unescape(re.sub(r"</?[a-zA-Z][^>]*>", "", lines)).strip()


def icon_files(properties: GLib.Variant) -> tuple[Source, ...]:
    """The icons an application keeps in files of its own."""
    attention = text(properties, "Status") == "NeedsAttention"
    kinds = ("AttentionIcon",) * attention + ("Icon", "OverlayIcon")
    return tuple(source for kind in kinds if (source := Source.read(properties, kind)).on_disk)


@dataclass(frozen=True, slots=True)
class Look:
    title: str
    tooltip: str
    visible: bool
    attention: bool
    icon: Artwork
    emblem: Artwork
    menu: str
    only_menu: bool

    @classmethod
    def read(cls, properties: GLib.Variant, files: Mapping[Source, Artwork]) -> Look:
        def choose(kind: str) -> Artwork:
            source = Source.read(properties, kind)
            return (
                files.get(source)
                or Artwork.themed(source.name)
                or Artwork(pixmaps=pixmaps(properties, f"{kind}Pixmap"))
            )

        status = text(properties, "Status")
        attention = status == "NeedsAttention"
        tip = lookup(properties, "ToolTip", "(sa(iiay)ss)")
        described = [plain(tip.get_child_value(i).get_string()[:1024]) for i in (2, 3)] if tip else []
        lines = [line for line in described if line]
        # Electron applications leave the title empty and name themselves in the tooltip.
        title = (
            text(properties, "Title").strip()
            or "".join(lines[:1]).partition("\n")[0]
            or re.sub(r"_status_icon_\d+$", "", text(properties, "Id").strip())
            or "Application"
        )
        if not lines or title.casefold() not in lines[0].casefold():
            lines.insert(0, title)
        # GNOME shows this text beside the icon, such as a network speed.
        if (label := text(properties, "XAyatanaLabel").strip()) and label not in lines:
            lines.append(label)
        icon = choose("AttentionIcon") if attention else Artwork()
        menu = lookup(properties, "Menu", "o")
        path = menu.get_string() if menu else text(properties, "Menu")
        only_menu = lookup(properties, "ItemIsMenu", "b")
        return cls(
            title=title,
            tooltip="\n".join(lines),
            visible=status != "Passive",
            attention=attention,
            icon=icon or choose("Icon"),
            emblem=choose("OverlayIcon"),
            menu=path if GLib.Variant.is_object_path(path) and path not in ("/", "/NO_DBUSMENU") else "",
            only_menu=bool(only_menu and only_menu.get_boolean()),
        )


class Item:
    def __init__(
        self,
        bus: Gio.DBusConnection,
        service: str,
        path: str,
        *,
        changed: Callable[[], None],
        gone: Callable[[Item], None],
        report: Report,
        used: Callable[[int], None],
    ) -> None:
        self.bus, self.service, self.path = bus, service, path
        self.used = used
        self.process = 0
        self.changed, self.gone, self.report = changed, gone, report
        self.look: Look | None = None
        self.properties: GLib.Variant | None = None
        self.files: dict[Source, Artwork] = {}
        self.wanted: tuple[Source, ...] = ()
        self.searches: dict[Source, bool] = {}  # Whether the file changed during the search.
        self.redrawn = True
        self.patience = 0
        self.peer: Peer | None = None
        self.subscription = 0
        self.refresh = Refresh(self.read, REFRESH_MS)
        self.attempts = ATTEMPTS
        self.watch = Gio.bus_watch_name_on_connection(
            bus,
            service,
            Gio.BusNameWatcherFlags.NONE,
            self.appeared,
            lambda *_: self.gone(self),
        )

    def appeared(self, bus: Gio.DBusConnection, _: str, owner: str) -> None:
        self.detach()
        self.redrawn = True
        self.peer = Peer(bus, owner, self.path, INTERFACE)
        self.subscription = self.peer.subscribe(self.announced)
        Peer(bus, DBUS, "/org/freedesktop/DBus", DBUS).call(
            "GetConnectionUnixProcessID", GLib.Variant("(s)", (owner,)), "(u)", self.identified
        )
        self.refresh.start()

    def identified(self, reply: GLib.Variant) -> None:
        self.process = reply.unpack()[0]

    def read(self) -> None:
        if self.peer:
            self.peer.call(
                "GetAll",
                GLib.Variant("(s)", (INTERFACE,)),
                "(a{sv})",
                self.loaded,
                self.failed,
                interface=PROPERTIES,
            )

    def announced(self, *args: object) -> None:
        signal = str(args[4])
        self.redrawn |= "Icon" in signal
        hidden = self.look is not None and not self.look.visible
        reading = self.refresh.busy or self.properties is not None
        # Nobody sees a hidden application, and showing it again reads everything.
        if signal == "NewStatus" or not hidden or reading:
            self.refresh.request()

    def loaded(self, reply: GLib.Variant) -> None:
        self.refresh.finish()
        self.properties = reply.get_child_value(0)
        self.wanted = icon_files(self.properties)
        self.files = {source: self.files[source] for source in self.wanted if source in self.files}
        for source in self.wanted:
            # Some applications redraw the same file.
            if self.redrawn or source not in self.files:
                self.search(source)
        self.redrawn = False
        self.settle()

    def settle(self) -> None:
        """Show the icon once its files are ready, or after a short wait."""
        if all(source in self.files and source not in self.searches for source in self.wanted):
            self.show()
            self.properties = None  # These can include large images.
        elif not self.patience:
            self.patience = GLib.timeout_add(FILE_MS, self.show)

    def search(self, source: Source) -> None:
        """Read a file in the background. The disk may be slow or never answer.

        Every file has its own thread, so one that hangs does not hold up the others.
        """
        if source in self.searches:
            self.searches[source] = True
            return
        if len(self.searches) >= MAX_SEARCHES:
            return
        self.searches[source] = False
        peer = self.peer
        settings = Gtk.Settings.get_default()
        theme = settings.get_property("gtk-icon-theme-name") if settings else ""

        def work() -> None:
            found = Artwork()
            try:
                found = source.load(theme)
            except Exception:
                logging.exception("Cannot load the tray icon %s of %s", source.name, self.service)
            finally:
                GLib.idle_add(self.found, peer, source, found)

        threading.Thread(target=work, daemon=True).start()

    def found(self, peer: Peer, source: Source, artwork: Artwork) -> bool:
        if peer is self.peer:
            changed = self.searches.pop(source)
            if source in self.wanted:
                self.files[source] = artwork
                if changed:
                    self.search(source)
            for other in self.wanted:
                # This one may have had to wait for a free search.
                if other not in self.files and other not in self.searches:
                    self.search(other)
            self.settle()
        return GLib.SOURCE_REMOVE

    def show(self) -> bool:
        if self.patience:
            GLib.source_remove(self.patience)
            self.patience = 0
        if self.properties is not None:
            look = Look.read(self.properties, self.files)
            if look != self.look:
                self.look = look
                self.changed()
        return GLib.SOURCE_REMOVE

    def failed(self, error: GLib.Error) -> None:
        self.refresh.finish()
        if self.look is None:
            self.attempts -= 1
            if self.attempts:
                self.refresh.request(1000)
                return
        elif not is_error(error, *GONE):
            # A busy application keeps its last icon until the next change.
            logging.warning("Cannot refresh the tray icon of %s: %s", self.service, error.message)
            return
        logging.warning("Removed the tray icon of %s: %s", self.service, error.message)
        self.gone(self)

    def _request(self, peer: Peer, method: str, args: GLib.Variant) -> None:
        title = self.look.title if self.look else "Application"

        def failed(error: GLib.Error) -> None:
            # Every action is optional in practice, and GNOME ignores missing ones too.
            # An application that quits in response never replies.
            if not is_error(error, Gio.DBusError.UNKNOWN_METHOD, Gio.DBusError.NO_REPLY):
                self.report(f"{title} did not respond", error.message)

        peer.call(method, args, failed=failed)

    def _authorize(self) -> None:
        """Let the application raise its window in response to this click."""
        self.used(self.process)
        display = Gdk.Display.get_default()
        if self.peer and display:
            token = display.get_app_launch_context().get_startup_notify_id(None, [])
            if token:
                self.peer.call("ProvideXdgActivationToken", GLib.Variant("(s)", (token,)))

    def _point(self, method: str, at: Point) -> None:
        self._authorize()
        if self.peer:
            self._request(self.peer, method, GLib.Variant("(ii)", at))

    def activate(self, at: Point) -> None:
        self._point("ContextMenu" if self.look and self.look.only_menu else "Activate", at)

    def activate_secondary(self, at: Point) -> None:
        self._point("SecondaryActivate", at)

    def context_menu(self, at: Point) -> None:
        self._point("ContextMenu", at)

    def scroll(self, step: int) -> None:
        if self.peer:
            self._request(self.peer, "Scroll", GLib.Variant("(is)", (step, "vertical")))

    def menu_event(self, menu: Peer, ident: int, event: str, timestamp: int) -> None:
        args = GLib.Variant("(isvu)", (ident, event, GLib.Variant("i", 0), timestamp))
        if event == "clicked":
            self._authorize()
            # The menu closes and stops its own calls before the application replies.
            self._request(Peer(self.bus, menu.owner, menu.path, MENU), "Event", args)
        else:
            menu.call("Event", args)

    def menu_peer(self) -> Peer | None:
        if not self.peer or not self.look or not self.look.menu:
            return None
        return Peer(self.bus, self.peer.owner, self.look.menu, MENU)

    def detach(self) -> None:
        self.refresh.stop()
        self.searches.clear()
        if self.patience:
            GLib.source_remove(self.patience)
            self.patience = 0
        if self.subscription:
            self.bus.signal_unsubscribe(self.subscription)
            self.subscription = 0
        if self.peer:
            self.peer.stop()
            self.peer = None

    def stop(self) -> None:
        Gio.bus_unwatch_name(self.watch)
        self.detach()
