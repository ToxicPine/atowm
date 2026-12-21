"""Resolve installed artwork on the host, even without a running desktop."""

from __future__ import annotations

import hashlib
import stat
from pathlib import Path

import gi
from atowm_common import icons
from atowm_common.desktop import GioUnix, installed

gi.require_version("Gtk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, Gio, GLib, Gtk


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


class Artwork:
    def __init__(self) -> None:
        self.theme = Gtk.IconTheme.new()
        self.theme.set_custom_theme(theme_name())
        self.files: dict[str, str] = {}

    def key(self, app: GioUnix.DesktopAppInfo) -> str:
        icon = app.get_icon()
        if not icon:
            return ""
        if isinstance(icon, Gio.FileIcon):
            path = icon.get_file().get_path()
        else:
            info = self.theme.lookup_by_gicon(icon, icons.SIZE, Gtk.IconLookupFlags.FORCE_SIZE)
            path = info.get_filename() if info else None
        if not path:
            return ""
        try:
            attrs = Path(path).stat()
        except OSError:
            return ""
        if not stat.S_ISREG(attrs.st_mode):
            return ""
        # Checking a menu must never render or read every image.
        stamp = f"{path}:{attrs.st_ino}:{attrs.st_size}:{attrs.st_mtime_ns}"
        key = hashlib.blake2s(stamp.encode(), digest_size=16).hexdigest()
        self.files[key] = path
        return key


def render(path: str) -> str:
    size = icons.SIZE
    image = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, size, size, True)
    canvas = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, size, size)
    if not image or not canvas:
        raise ValueError("Could not render icon")
    canvas.fill(0)
    w, h = image.get_width(), image.get_height()
    image.copy_area(0, 0, w, h, canvas, (size - w) // 2, (size - h) // 2)
    return icons.pack(canvas.get_pixels())


def fetch(desktops: str) -> dict[str, str]:
    wanted = set(desktops.splitlines())
    if not 0 < len(wanted) <= icons.BATCH:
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
        if key := artwork.key(app):
            try:
                result[key] = render(artwork.files[key])
            except (GLib.Error, ValueError):
                pass  # An unreadable icon should not lose the rest of the batch.
        if not wanted:
            break
    return result
