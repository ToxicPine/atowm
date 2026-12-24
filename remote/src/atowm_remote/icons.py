"""Resolve installed artwork on the host, even without a running desktop."""

from __future__ import annotations

import base64
import hashlib
import stat
import zlib
from pathlib import Path
from typing import NamedTuple

import gi
from atowm_common.colors import rgb
from atowm_common.desktop import GioUnix, installed

gi.require_version("Gtk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk

SIZE = 144  # The desktop's largest icon at 2×.
BATCH = 24


def theme_name() -> str:
    settings = GLib.KeyFile.new()
    try:
        settings.load_from_file(
            str(Path(GLib.get_user_config_dir()) / "gtk-3.0/settings.ini"), GLib.KeyFileFlags.NONE
        )
        return settings.get_string("Settings", "gtk-icon-theme-name")
    except GLib.Error:
        pass
    source = Gio.SettingsSchemaSource.get_default()
    if source and (schema := source.lookup("org.gnome.desktop.interface", True)):
        return Gio.Settings.new_full(schema, None, None).get_string("icon-theme")
    return "Adwaita"


class Source(NamedTuple):
    key: str
    info: Gtk.IconInfo


class Artwork:
    def __init__(self) -> None:
        self.theme = Gtk.IconTheme.new()
        self.theme.set_custom_theme(theme_name())

    def lookup(self, app: GioUnix.DesktopAppInfo) -> Source | None:
        icon = app.get_icon()
        if not icon:
            return None
        try:
            info = self.theme.lookup_by_gicon(icon, SIZE, Gtk.IconLookupFlags.FORCE_SIZE)
            if not info or not (path := info.get_filename()):
                return None
            attrs = Path(path).stat()
        except (OSError, GLib.Error):
            return None
        if not stat.S_ISREG(attrs.st_mode):
            return None
        # Checking a menu must never render or read every image.
        stamp = f"{path}:{attrs.st_ino}:{attrs.st_size}:{attrs.st_mtime_ns}:{attrs.st_ctime_ns}"
        return Source(hashlib.blake2s(stamp.encode(), digest_size=16).hexdigest(), info)


def render(info: Gtk.IconInfo) -> str:
    # GTK tints symbolic artwork for the dark desktop and leaves full color intact.
    image, _ = info.load_symbolic(Gdk.RGBA(*rgb("textStrong"), 1))
    canvas = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, SIZE, SIZE)
    if not canvas:
        raise ValueError("Could not render icon")
    canvas.fill(0)
    w, h = image.get_width(), image.get_height()
    image.copy_area(0, 0, w, h, canvas, (SIZE - w) // 2, (SIZE - h) // 2)
    # Lossless. Only fixed-size RGBA pixels cross to the desktop.
    pixels = canvas.get_pixels()
    if len(pixels) != SIZE * SIZE * 4:
        raise ValueError("Unexpected icon dimensions")
    return base64.b64encode(zlib.compress(pixels, 3)).decode("ascii")


def fetch(desktops: str) -> dict[str, str]:
    wanted = set(desktops.split("\n"))
    if "" in wanted or len(wanted) > BATCH:
        raise ValueError("Invalid icon request")
    # Only entries visible in this user's menu can name a file. Recompute
    # the revision so a change since discovery cannot poison an older key.
    artwork = Artwork()
    result = {}
    for app in installed(False):
        desktop = app.get_id()
        if not desktop or desktop not in wanted:
            continue
        wanted.remove(desktop)
        if source := artwork.lookup(app):
            try:
                result[source.key] = render(source.info)
            except (GLib.Error, ValueError):
                pass  # An unreadable icon should not lose the rest of the batch.
        if not wanted:
            break
    return result
