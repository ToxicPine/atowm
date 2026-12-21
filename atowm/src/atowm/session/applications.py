"""A remote desktop menu lives as long as its shared SSH connection."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from itertools import batched
from typing import TYPE_CHECKING

from atowm_common import icons
from atowm_viewer import Target
from atowm_viewer.client import RemoteApp, RequestError, check_menu_path, discover, fetch_icons

from atowm.reading import Checking, Failed, Ready, State
from atowm.ui.bindings import Gdk, GdkPixbuf, GLib, Gtk

if TYPE_CHECKING:
    from atowm.session.ssh import Connection

REFRESH_SECONDS = 30
MAX_ICONS = 512


def icon_sources(apps: list[RemoteApp]) -> dict[str, RemoteApp]:
    """Fetch shared artwork once, in launcher order, with a bounded working set."""
    sources = {}
    for app in sorted(apps, key=lambda a: a.name.casefold()):
        if app.icon and "\n" not in app.desktop:
            sources.setdefault(app.icon, app)
            if len(sources) == MAX_ICONS:
                break
    return sources


def pixbuf(pixels: bytes) -> GdkPixbuf.Pixbuf:
    size = icons.SIZE
    return GdkPixbuf.Pixbuf.new_from_bytes(
        GLib.Bytes.new(pixels), GdkPixbuf.Colorspace.RGB, True, 8, size, size, 4 * size
    )


class Applications:
    """GTK owns the snapshot. Workers only publish results for the current visit."""

    def __init__(self, link: Connection) -> None:
        self.link = link
        # One slow host cannot occupy the shell's shared pool on repeated visits.
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="remote-menu")
        self.entries: list[RemoteApp] = []
        self.menus: dict[Target, State[list[RemoteApp]]] = {}
        self.error: Failed | None = None
        self.keys: dict[str, str] = {}
        self.icons: dict[str, GdkPixbuf.Pixbuf | None] = {}
        self.images: set[RemoteImage] = set()
        self.timer = 0
        self.pending: threading.Event | None = None

    def menu(self, target: Target) -> State[list[RemoteApp]]:
        if target not in self.menus:
            state = self.menus[target] = State[list[RemoteApp]]()
            if self.error:
                state.publish(self.error)
        return self.menus[target]

    def stop(self) -> None:
        self.cancel()
        self.worker.shutdown(wait=False, cancel_futures=True)
        self.entries = []
        self.menus.clear()
        self.keys.clear()
        self.icons.clear()
        self.images.clear()

    def cancel(self) -> None:
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        if self.pending:
            self.pending.set()
            self.pending = None

    def restart(self, error: Failed | None) -> None:
        """A new login must revalidate each directory before showing its apps."""
        self.error = error
        for state in self.menus.values():
            state.publish(error or Checking())
        if error:
            # Retry unreadable files on a fresh login, keeping successful artwork.
            self.icons = {key: image for key, image in self.icons.items() if image is not None}
        self.refresh()

    def refresh(self) -> None:
        self.cancel()
        if not self.link.projects or not self.link.control or self.link.stopped.is_set():
            return
        self.pending = threading.Event()
        self.worker.submit(
            self.load, self.pending, frozenset(self.link.projects), self.link.control, set(self.icons)
        )

    def load(
        self, cancelled: threading.Event, targets: frozenset[Target], control: str, cached: set[str]
    ) -> None:
        try:
            sources: dict[str, RemoteApp] | None = None
            for target in targets:
                if cancelled.is_set():
                    return
                try:
                    if sources is None:
                        apps = discover(target, control)
                        sources = icon_sources(apps)
                        GLib.idle_add(self.publish, cancelled, target, apps, set(sources))
                    else:
                        check_menu_path(target, control)
                        GLib.idle_add(self.checked_path, cancelled, target, None)
                except (OSError, ValueError) as error:
                    summary = (
                        error.summary if isinstance(error, RequestError) else "Remote apps unavailable"
                    )
                    GLib.idle_add(self.checked_path, cancelled, target, Failed(summary, str(error)))
            if sources:
                self.load_icons(cancelled, control, sources, cached)
        finally:
            GLib.idle_add(self.finished, cancelled)

    def load_icons(
        self, cancelled: threading.Event, control: str, sources: dict[str, RemoteApp], cached: set[str]
    ) -> None:
        missing = (app for key, app in sources.items() if key not in cached)
        for batch in batched(missing, icons.BATCH):
            if cancelled.is_set():
                return
            try:
                pixels = fetch_icons(self.link.target, batch, control)
            except (OSError, ValueError):
                continue  # Retry this batch next time. Later batches may still succeed.
            # A successful reply can omit a broken file. Remember the miss
            # until the revision changes or we reconnect.
            images = {a.icon: pixbuf(pixels[a.icon]) if a.icon in pixels else None for a in batch}
            GLib.idle_add(self.received, cancelled, images)

    def checked_path(self, cancelled: threading.Event, target: Target, error: Failed | None) -> None:
        if not cancelled.is_set():
            self.menu(target).publish(error or Ready(self.entries))

    def publish(
        self, cancelled: threading.Event, target: Target, apps: list[RemoteApp], keep: set[str]
    ) -> None:
        if cancelled.is_set():
            return
        if apps != self.entries:
            # Picker rows follow object identity. Keep unchanged entries intact.
            old = {app: app for app in self.entries}
            self.entries = [old.get(app, app) for app in apps]
            old_keys = self.keys
            self.keys = {app.desktop: app.icon for app in apps if app.icon in keep}
            self.icons = {k: value for k, value in self.icons.items() if k in keep}
            for image in self.images:
                if old_keys.get(image.desktop) != self.keys.get(image.desktop):
                    image.refresh()
            # All verified folders on this connection share one desktop.
            for state in self.menus.values():
                if isinstance(state.current, Ready):
                    state.publish(Ready(self.entries))
        self.checked_path(cancelled, target, None)

    def received(self, cancelled: threading.Event, images: dict[str, GdkPixbuf.Pixbuf | None]) -> None:
        if cancelled.is_set():
            return
        self.icons.update(images)
        for image in self.images:
            if self.keys.get(image.desktop) in images:
                image.refresh()

    def finished(self, cancelled: threading.Event) -> None:
        if not cancelled.is_set():
            self.pending = None
            self.timer = GLib.timeout_add_seconds(REFRESH_SECONDS, self.refresh)


class RemoteImage(Gtk.Image):
    """Keep the row and its geometry in place as artwork arrives or the scale changes."""

    def __init__(self, menu: Applications | None, desktop: str, size: int) -> None:
        super().__init__()
        self.menu = menu
        self.desktop = desktop
        self.size = size
        self.set_pixel_size(size)
        if menu:
            menu.images.add(self)
            self.connect("destroy", menu.images.discard)
            self.connect("notify::scale-factor", self.refresh)
        self.refresh()

    def refresh(self, *_: object) -> None:
        pixbuf = self.menu.icons.get(self.menu.keys.get(self.desktop, "")) if self.menu else None
        if not pixbuf:
            self.set_from_icon_name("computer-symbolic", Gtk.IconSize.DND)
            return
        scale = self.get_scale_factor()
        pixels = self.size * scale
        scaled = pixbuf.scale_simple(pixels, pixels, GdkPixbuf.InterpType.BILINEAR)
        if scaled:
            self.set_from_surface(Gdk.cairo_surface_create_from_pixbuf(scaled, scale, None))
