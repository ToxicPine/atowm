"""Show an application's exported menu with the desktop's own menu widgets."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from atowm.tray.icon import MAX_FILE, SIZE, Artwork, ArtworkImage, decode
from atowm.tray.item import Item
from atowm.tray.peer import Refresh, lookup, text
from atowm.ui import glyphs
from atowm.ui.bindings import GLib, Gtk
from atowm.ui.widgets import ActionList, box, clipped_label

LAYOUT = "(ia{sv}av)"
MAX_ROWS = 500
REFRESH_MS = 30


@dataclass
class Budget:
    """What one application can spend on its whole menu, including every submenu."""

    rows: int = MAX_ROWS
    image_bytes: int = MAX_FILE

    def image(self, value: GLib.Variant | None) -> Artwork:
        size = value.n_children() if value else 0
        if value is None or size > self.image_bytes:
            return Artwork()
        self.image_bytes -= size
        return Artwork(pixmaps=decode(value.get_data_as_bytes().get_data() or b""))


@dataclass(frozen=True, slots=True)
class Node:
    ident: int
    label: str = ""
    separator: bool = False
    enabled: bool = True
    checked: bool | None = None  # None without a checkbox or radio button.
    icon: Artwork = Artwork()
    children: tuple[Node, ...] | None = None  # None without a submenu.

    @property
    def shape(self) -> tuple[object, ...]:
        """Rows with the same shape can be updated while the menu is open."""
        return self.ident, self.separator, self.checked is None, self.children is None


def caption(label: str) -> str:
    """Drop mnemonic markers. A doubled underscore stands for a literal one."""
    return "_".join(part.replace("_", "") for part in label.split("__"))


def parse(layout: GLib.Variant, budget: Budget | None = None) -> Node:
    budget = budget or Budget()
    properties = layout.get_child_value(1)
    enabled = lookup(properties, "enabled", "b")
    state = lookup(properties, "toggle-state", "i")
    nested = layout.get_child_value(2)
    children: list[Node] = []
    for i in range(nested.n_children()):
        if not budget.rows:
            break
        budget.rows -= 1
        child = nested.get_child_value(i).get_variant()
        if child.get_type_string() != LAYOUT:
            continue
        visible = lookup(child.get_child_value(1), "visible", "b")
        if visible is not None and not visible.get_boolean():
            continue
        node = parse(child, budget)
        # Hidden rows can leave separators next to each other or at the top.
        if not node.separator or (children and not children[-1].separator):
            children.append(node)
    if children and children[-1].separator:
        children.pop()
    submenu = text(properties, "children-display") == "submenu"
    return Node(
        ident=layout.get_child_value(0).get_int32(),
        label=caption(text(properties, "label")),
        separator=text(properties, "type") == "separator",
        enabled=enabled is None or enabled.get_boolean(),
        checked=bool(state and state.get_int32() == 1)
        if text(properties, "toggle-type") in ("checkmark", "radio")
        else None,
        icon=Artwork.themed(text(properties, "icon-name"))
        or budget.image(lookup(properties, "icon-data", "ay")),
        children=tuple(children) if children or submenu else None,
    )


class Row(Gtk.MenuItem):
    def __init__(self, node: Node, menu: AppMenu) -> None:
        super().__init__()
        self.content = box(spacing=11)
        self.image: ArtworkImage | None = None
        self.caption = clipped_label(node.label, "menuLabel", 40)
        self.content.pack_start(self.caption, True, True, 0)
        self.tick: glyphs.Icon | None = None
        if node.checked is not None:
            self.tick = glyphs.Icon(glyphs.CHECK, 18)
            self.content.add(self.tick)
        self.add(self.content)
        self.submenu: ActionList | None = None
        if node.children is None:
            self.connect("activate", lambda _: menu.clicked(node.ident))
        else:
            self.submenu = ActionList()
            self.submenu.connect("show", lambda _: menu.opened(node.ident))
            self.submenu.connect("hide", lambda _: menu.closed(node.ident))
            self.submenu.connect("destroy", lambda widget: menu.nodes.pop(widget, None))
            self.set_submenu(self.submenu)
        self.show_all()

    def update(self, node: Node, *, icons: bool) -> None:
        self.caption.set_text(node.label)
        self.get_accessible().set_name(node.label)
        self.get_accessible().set_description("Selected" if node.checked else "")
        self.set_sensitive(node.enabled)
        if self.tick:
            self.tick.set_opacity(1 if node.checked else 0)
        # Align every label when any row has an icon.
        if icons and self.image is None:
            self.image = ArtworkImage(SIZE, fallback="")
            self.image.set_size_request(SIZE, SIZE)
            self.content.pack_start(self.image, False, True, 0)
            self.content.reorder_child(self.image, 0)
        if self.image:
            self.image.set_visible(icons)
            self.image.display(node.icon)


class AppMenu:
    """Read the layout when the menu opens, then follow changes until it closes."""

    def __init__(
        self,
        item: Item,
        widget: ActionList,
        done: Callable[[bool], object],
        failed: Callable[[str], object],
    ) -> None:
        """Done receives whether the menu has any rows. Only one of the two is called, once."""
        self.item, self.widget = item, widget
        self.done, self.failed = done, failed
        self.settled = False
        self.peer = item.menu_peer()
        self.subscription = 0
        self.refresh = Refresh(self.read, REFRESH_MS)
        self.nodes: dict[Gtk.Widget, tuple[Node, ...]] = {}
        self.shown: dict[int, int] = {}  # The pending close of every open menu, or 0.
        widget.connect("destroy", lambda _: self.stop())
        if self.peer is None:
            self.settle(lambda: failed("The application closed its menu."))
            return
        self.subscription = self.peer.subscribe(self.changed)
        # Many applications fill the menu only after one of these.
        self.opened(0)
        self.refresh.start()

    def settle(self, report: Callable[[], object]) -> None:
        if not self.settled:
            self.settled = True
            report()

    def read(self) -> None:
        def loaded(reply: GLib.Variant) -> None:
            self.refresh.finish()
            rows = parse(reply.get_child_value(1)).children or ()
            self.fill(self.widget, rows)
            self.settle(lambda: self.done(bool(rows)))

        def failed(error: GLib.Error) -> None:
            self.refresh.finish()
            self.settle(lambda: self.failed(error.message))

        if self.peer:
            self.peer.call(
                "GetLayout", GLib.Variant("(iias)", (0, -1, ())), f"(u{LAYOUT})", loaded, failed
            )

    def changed(self, *args: object) -> None:
        if args[4] in ("LayoutUpdated", "ItemsPropertiesUpdated"):
            self.refresh.request()

    def fill(self, menu: ActionList, nodes: tuple[Node, ...]) -> None:
        old = self.nodes.get(menu)
        if old == nodes:
            return
        self.nodes[menu] = nodes
        # Keep the highlighted row and any open submenu when only its contents change.
        if old is None or [node.shape for node in old] != [node.shape for node in nodes]:
            for child in menu.get_children():
                child.destroy()
            for node in nodes:
                menu.append(Gtk.SeparatorMenuItem(visible=True) if node.separator else Row(node, self))
        icons = any(node.icon for node in nodes)
        for row, node in zip(menu.get_children(), nodes, strict=True):
            if isinstance(row, Row):
                row.update(node, icons=icons)
                if row.submenu is not None:
                    self.fill(row.submenu, node.children or ())

    def _event(self, ident: int, event: str) -> None:
        if self.peer:
            self.item.menu_event(self.peer, ident, event, Gtk.get_current_event_time())

    def opened(self, ident: int) -> None:
        self.leave(ident)
        self.shown[ident] = 0
        self._event(ident, "opened")
        if self.peer:
            # Announced changes arrive as signals. Some applications only return true,
            # and Dropbox returns nothing at all.
            self.peer.call(
                "AboutToShow",
                GLib.Variant("(i)", (ident,)),
                "r",
                lambda reply: reply.unpack() != (False,) and self.refresh.request(),
            )

    def closed(self, ident: int) -> None:
        # GTK hides a menu before it activates the chosen row. An application can
        # discard its rows on close, so the click has to arrive first.
        if self.shown.get(ident) == 0:
            self.shown[ident] = GLib.idle_add(self.leave, ident)

    def leave(self, ident: int) -> bool:
        if (pending := self.shown.pop(ident, None)) is not None:
            if pending:
                GLib.source_remove(pending)
            self._event(ident, "closed")
        return GLib.SOURCE_REMOVE

    def clicked(self, ident: int) -> None:
        self._event(ident, "clicked")

    def stop(self) -> None:
        self.refresh.stop()
        for ident in reversed(tuple(self.shown)):
            self.leave(ident)
        if self.peer:
            self.peer.bus.signal_unsubscribe(self.subscription)
            self.peer.stop()
            self.peer = None
