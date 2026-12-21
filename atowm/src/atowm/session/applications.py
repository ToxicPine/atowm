"""A remote desktop menu lives as long as its shared SSH connection."""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from itertools import batched
from typing import TYPE_CHECKING

from atowm_common import icons
from atowm_viewer import Target
from atowm_viewer.client import RemoteApp, RequestError, discover, fetch_icons

from atowm.ui.bindings import Gdk, GdkPixbuf, GLib, Gtk

if TYPE_CHECKING:
    from atowm.session.ssh import Connection

REFRESH_SECONDS = 30
MAX_ICONS = 512


def icon_sources(apps: list[RemoteApp]) -> dict[str, RemoteApp]:
    """Fetch shared artwork once, in launcher order, with a bounded working set."""
    sources = {}
    for app in sorted(apps, key=lambda a: a.name.casefold()):
        if app.icon:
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

    def __init__(self, link: Connection, pool: ThreadPoolExecutor) -> None:
        self.link = link
        self.pool = pool
        self.menus: dict[Target, list[RemoteApp] | RequestError] = {}
        self.listeners: set[Callable[[], None]] = set()
        self.keys: dict[str, str] = {}
        self.icons: dict[str, GdkPixbuf.Pixbuf] = {}
        self.images: set[RemoteImage] = set()
        self.timer = 0
        self.pending: threading.Event | None = None

    def stop(self) -> None:
        self.cancel()
        self.menus.clear()
        self.keys.clear()
        self.icons.clear()
        self.images.clear()
        self.listeners.clear()

    def cancel(self) -> None:
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        if self.pending:
            self.pending.set()
            self.pending = None

    def restart(self) -> None:
        """A login or the set of visible projects changed. Retire old replies."""
        projects = self.link.projects
        if self.link.error:
            self.menus = dict.fromkeys(projects, self.link.error)
        elif projects:
            self.menus = {t: m for t, m in self.menus.items() if t in projects and isinstance(m, list)}
        self.refresh()
        self.changed()

    def refresh(self) -> None:
        self.cancel()
        if not self.link.projects or not self.link.control or self.link.stopped.is_set():
            return
        self.pending = threading.Event()
        self.pool.submit(self.load, self.pending, self.link.projects, self.link.control, set(self.icons))

    def load(
        self, cancelled: threading.Event, targets: set[Target], control: str, cached: set[str]
    ) -> None:
        try:
            artwork: dict[str, RemoteApp] = {}
            for target in targets:
                if cancelled.is_set():
                    return
                try:
                    apps = discover(target, control)
                except (OSError, ValueError) as error:
                    issue = (
                        error
                        if isinstance(error, RequestError)
                        else RequestError("Remote apps unavailable", str(error))
                    )
                    GLib.idle_add(self.publish, cancelled, target, issue)
                else:
                    GLib.idle_add(self.publish, cancelled, target, apps)
                    # Directories have separate validity checks but share one desktop.
                    if not artwork:
                        artwork = icon_sources(apps)
            missing = (app for key, app in artwork.items() if key not in cached)
            for batch in batched(missing, icons.BATCH):
                if cancelled.is_set():
                    return
                pixels = fetch_icons(self.link.target, batch, control)
                images = {key: pixbuf(data) for key, data in pixels.items()}
                GLib.idle_add(self.received, cancelled, images)
        except (OSError, ValueError):
            pass  # Icon transport is optional. Retry missing artwork on the next refresh.
        finally:
            GLib.idle_add(self.finished, cancelled)

    def publish(
        self, cancelled: threading.Event, target: Target, menu: list[RemoteApp] | RequestError
    ) -> None:
        if cancelled.is_set():
            return
        previous = self.menus.get(target)
        if isinstance(menu, list):
            if menu == previous:
                return
            if isinstance(previous, list):
                # Picker rows follow object identity. Keep unchanged entries intact.
                old = {app: app for app in previous}
                menu = [old.get(app, app) for app in menu]
            old_keys = self.keys
            self.keys = {app.desktop: app.icon for app in menu if app.icon}
            keep = icon_sources(menu)
            self.icons = {k: value for k, value in self.icons.items() if k in keep}
            for image in self.images:
                if old_keys.get(image.desktop) != self.keys.get(image.desktop):
                    image.refresh()
        self.menus[target] = menu
        self.changed()

    def changed(self) -> None:
        for update in self.listeners.copy():
            update()

    def received(self, cancelled: threading.Event, images: dict[str, GdkPixbuf.Pixbuf]) -> None:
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
