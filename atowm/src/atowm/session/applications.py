"""A remote desktop menu lives as long as its shared SSH connection."""

from __future__ import annotations

import zlib
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from itertools import batched
from typing import TYPE_CHECKING

from atowm_common import icons
from atowm_viewer.client import RemoteApp, RemoteMenu, RequestError, Scan, discover, fetch_icons

from atowm.reading import Checking, Failed, Ready, State
from atowm.ui.bindings import Gdk, GdkPixbuf, GLib, Gtk

if TYPE_CHECKING:
    from atowm.session.ssh import Connection

MAX_ICONS = 512
LAUNCHER_SIZE = 32
type Report = Callable[[str, str], object]


def icon_sources(apps: list[RemoteApp]) -> dict[str, RemoteApp]:
    """Fetch shared artwork once, in launcher order, with a bounded working set."""
    sources = {}
    for app in sorted(apps, key=lambda a: a.name.casefold()):
        if app.icon and "\n" not in app.desktop:
            sources.setdefault(app.icon, app)
            if len(sources) == MAX_ICONS:
                break
    return sources


def scale(pixels: bytes, size: int) -> GdkPixbuf.Pixbuf:
    original = GdkPixbuf.Pixbuf.new_from_bytes(
        GLib.Bytes.new(pixels), GdkPixbuf.Colorspace.RGB, True, 8, icons.SIZE, icons.SIZE, 4 * icons.SIZE
    )
    if size == icons.SIZE:
        return original
    return original.scale_simple(size, size, GdkPixbuf.InterpType.BILINEAR) or original


class Artwork:
    """Prepare the common size off-thread. Keep the validated original lossless."""

    __slots__ = ("source", "thumbnail")

    def __init__(self, image: icons.Decoded) -> None:
        self.source = image.compressed
        self.thumbnail = scale(image.pixels, LAUNCHER_SIZE)

    def render(self, size: int, factor: int) -> GdkPixbuf.Pixbuf:
        pixels = size * factor
        if self.thumbnail.get_width() == pixels:
            return self.thumbnail
        # Always scale the original. Keep one launcher thumbnail for the
        # current output, never a separate copy for every guide pane size.
        result = scale(zlib.decompress(self.source), pixels)
        if size == LAUNCHER_SIZE:
            self.thumbnail = result
        return result


class Applications(State[list[RemoteApp]]):
    """GTK owns the snapshot. Workers only publish results for the current visit."""

    def __init__(self, link: Connection) -> None:
        super().__init__()
        self.link = link
        # One slow host cannot occupy the shell's shared pool on repeated visits.
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="remote-menu")
        self.snapshot: RemoteMenu | None = None
        self.keys: dict[str, str] = {}
        self.icons: dict[str, Artwork] = {}
        self.images: set[RemoteImage] = set()
        self.again: Report | None = None
        self.pending: Scan | None = None

    def stop(self) -> None:
        self.cancel()
        self.worker.shutdown(wait=False, cancel_futures=True)
        self.publish(Checking())
        self.snapshot = None
        self.keys.clear()
        self.icons.clear()
        self.images.clear()

    def cancel(self) -> None:
        self.again = None
        if self.pending:
            self.pending.cancel()
            self.pending = None

    def restart(self, error: Failed | None) -> None:
        # Keep the last validated snapshot across outages, even though the
        # launcher must not offer it to new callers until SSH confirms it.
        self.cancel()
        self.publish(error or Checking())
        if not error:
            self.refresh()

    def refresh(self, report: Report | None = None) -> None:
        control = self.link.control
        if not control or self.link.stopped.is_set():
            raise ValueError("SSH is not connected")
        if self.pending:
            # A package may have been installed after the current scan began.
            # Collapse all such requests into one follow-up scan.
            if report:
                self.again = report
            return
        self.pending = Scan()
        self.worker.submit(self.load, self.pending, control, self.snapshot, set(self.icons), report)

    def load(
        self,
        scan: Scan,
        control: str,
        previous: RemoteMenu | None,
        cached: set[str],
        report: Report | None,
    ) -> None:
        try:
            if scan.cancelled:
                return
            try:
                menu = discover(self.link.target, control, previous, scan=scan)
            except (OSError, ValueError) as error:
                summary = error.summary if isinstance(error, RequestError) else "Remote apps unavailable"
                GLib.idle_add(self.failed, scan, Failed(summary, str(error)), report)
                return
            if scan.cancelled:
                return
            sources = icon_sources(menu.apps)
            GLib.idle_add(self.loaded, scan, menu, set(sources))
            self.load_icons(scan, control, sources, cached)
        finally:
            GLib.idle_add(self.finished, scan)

    def load_icons(
        self, scan: Scan, control: str, sources: dict[str, RemoteApp], cached: set[str]
    ) -> None:
        missing = (app for key, app in sources.items() if key not in cached)
        for batch in batched(missing, icons.BATCH):
            if scan.cancelled:
                return
            try:
                batch_icons = fetch_icons(self.link.target, batch, control, scan=scan)
            except (OSError, ValueError):
                continue  # Retry this batch next time. Later batches may still succeed.
            if scan.cancelled:
                return
            # Keep only successes. A manual sync or reconnect retries missing artwork.
            images = {key: Artwork(data) for key, data in batch_icons.items()}
            GLib.idle_add(self.received, scan, images)

    def failed(self, scan: Scan, error: Failed, report: Report | None) -> None:
        if scan.cancelled:
            return
        self.publish(error)
        if report:
            report(
                f"Could not refresh apps on {self.link.target.destination}",
                error.detail or error.message,
            )

    def loaded(self, scan: Scan, menu: RemoteMenu, keep: set[str]) -> None:
        if scan.cancelled:
            return
        if self.snapshot is not menu:
            if self.snapshot:
                # Picker rows follow object identity. Keep unchanged entries intact.
                old = {app: app for app in self.snapshot.apps}
                menu = RemoteMenu([old.get(app, app) for app in menu.apps], menu.revision)
            self.snapshot = menu
            old_keys = self.keys
            self.keys = {app.desktop: app.icon for app in menu.apps if app.icon in keep}
            self.icons = {k: value for k, value in self.icons.items() if k in keep}
            for image in self.images:
                if old_keys.get(image.desktop) != self.keys.get(image.desktop):
                    image.refresh()
        self.publish(Ready(menu.apps))

    def received(self, scan: Scan, images: dict[str, Artwork]) -> None:
        if scan.cancelled:
            return
        self.icons.update(images)
        for image in self.images:
            if self.keys.get(image.desktop) in images:
                image.refresh()

    def finished(self, scan: Scan) -> None:
        if not scan.cancelled:
            self.pending = None
            if report := self.again:
                self.again = None
                self.refresh(report)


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
        image = self.menu.icons.get(self.menu.keys.get(self.desktop, "")) if self.menu else None
        if not image:
            self.set_from_icon_name("computer-symbolic", Gtk.IconSize.DND)
            return
        factor = self.get_scale_factor()
        pixbuf = image.render(self.size, factor)
        self.set_from_surface(Gdk.cairo_surface_create_from_pixbuf(pixbuf, factor, None))
