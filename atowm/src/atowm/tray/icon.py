"""Choose, load and draw application icons in the same order as GNOME's AppIndicator extension."""

from __future__ import annotations

import os
import re
import stat
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

import cairo

from atowm.tray.peer import lookup, text
from atowm.ui import glyphs
from atowm.ui.bindings import Gdk, GdkPixbuf, Gio, GLib, Gtk

SIZE = 16
EMBLEM = 10
FALLBACK = "application-x-executable-symbolic"
MAX_PIXMAP = 1024
MAX_PIXMAPS = 32
MAX_FILE = 1 << 20
# A status icon never needs more than this. Larger copies would only use memory.
LARGEST = 64
# Vector images are drawn at one, two and three times the size of an icon.
SIDES = (SIZE, SIZE * 2, SIZE * 3)


@dataclass(frozen=True, slots=True)
class Pixmap:
    width: int
    height: int
    data: bytes  # ARGB32 in network byte order.

    def render(self, size: int) -> GdkPixbuf.Pixbuf | None:
        rgba = bytearray(len(self.data))
        for target, source in enumerate((1, 2, 3, 0)):
            rgba[target::4] = self.data[source::4]
        pixbuf = GdkPixbuf.Pixbuf.new_from_bytes(
            GLib.Bytes.new(bytes(rgba)),
            GdkPixbuf.Colorspace.RGB,
            True,
            8,
            self.width,
            self.height,
            self.width * 4,
        )
        zoom = size / max(self.width, self.height)
        if zoom == 1:
            return pixbuf
        width, height = (max(1, round(side * zoom)) for side in (self.width, self.height))
        return pixbuf.scale_simple(width, height, GdkPixbuf.InterpType.BILINEAR)


def pixmaps(properties: GLib.Variant, key: str) -> tuple[Pixmap, ...]:
    """Smallest first, up to the first one large enough for every display scale."""
    images = lookup(properties, key, "a(iiay)")
    if images is None:
        return ()
    found = []
    for i in range(min(images.n_children(), MAX_PIXMAPS)):
        image = images.get_child_value(i)
        width, height = (image.get_child_value(axis).get_int32() for axis in (0, 1))
        data = image.get_child_value(2)
        if (
            0 < width <= MAX_PIXMAP
            and 0 < height <= MAX_PIXMAP
            and data.n_children() == width * height * 4
        ):
            found.append((width, height, data))
    found.sort(key=lambda image: image[0] * image[1])
    enough = next((i for i, image in enumerate(found) if min(image[:2]) >= LARGEST), len(found))
    return tuple(
        Pixmap(width, height, data.get_data_as_bytes().get_data() or b"")
        for width, height, data in found[: enough + 1]
    )


def decode(data: bytes) -> tuple[Pixmap, ...]:
    """Read an image file. Safe outside the GTK thread."""
    found = []
    for side in SIDES:
        image, vector = decode_at(data, side)
        if image:
            found.append(image)
        if not vector:
            break
    return tuple(found)


def decode_at(data: bytes, side: int) -> tuple[Pixmap | None, bool]:
    """Draw vector images at this size. Read others at their own size, within reason."""
    loader = GdkPixbuf.PixbufLoader()
    vector = oversized = False

    def prepared(_: GdkPixbuf.PixbufLoader, width: int, height: int) -> None:
        nonlocal vector, oversized
        form = loader.get_format()
        vector = form is not None and form.is_scalable()
        oversized = not vector and max(width, height) > MAX_PIXMAP
        zoom = (side if vector else LARGEST) / max(width, height, 1)
        if vector or zoom < 1:
            loader.set_size(max(1, round(width * zoom)), max(1, round(height * zoom)))

    loader.connect("size-prepared", prepared)
    try:
        # A small file can unpack to a huge image. Stop as soon as its header says so.
        for start in range(0, len(data), 4096):
            if oversized:
                break
            loader.write(data[start : start + 4096])
    except GLib.Error:
        oversized = True
    try:
        loader.close()
    except GLib.Error:
        return None, False
    image = None if oversized else loader.get_pixbuf()
    pixbuf = image and image.add_alpha(False, 0, 0, 0)
    if not pixbuf:
        return None, False
    rgba = pixbuf.read_pixel_bytes().get_data() or b""
    argb = bytearray(len(rgba))
    for target, source in enumerate((3, 0, 1, 2)):
        argb[target::4] = rgba[source::4]
    return Pixmap(pixbuf.get_width(), pixbuf.get_height(), bytes(argb)), vector


def names(name: str) -> tuple[str, ...]:
    """Symbolic icons can be tinted, so prefer them wherever the icon comes from."""
    name = name.removesuffix(".svg").removesuffix(".png")
    if not name:
        return ()
    return (name,) if name.endswith("-symbolic") else (f"{name}-symbolic", name)


class Source(NamedTuple):
    """An icon name together with the application's own folder."""

    name: str
    folder: str

    @classmethod
    def read(cls, properties: GLib.Variant, kind: str) -> Source:
        """Kind is Icon, AttentionIcon or OverlayIcon."""
        return cls(text(properties, f"{kind}Name", 4096), text(properties, "IconThemePath", 4096))

    @property
    def on_disk(self) -> bool:
        return self.name.startswith("/") or bool(self.name and self.folder)

    def files(self, theme: str) -> Iterator[Path]:
        """The folder can be flat or contain complete icon themes."""
        if self.name.startswith("/"):
            yield Path(self.name)
            return
        # Themes use either size/category or category/size.
        themes = [list(Path(self.folder, base).glob("*/*/")) for base in (theme, "hicolor")]
        for name in names(self.name):
            files = [name + ".svg", name + ".png"]
            yield from (Path(self.folder, file) for file in files)
            for folders in themes:
                found = (
                    path for folder in folders for file in files if (path := folder / file).exists()
                )
                yield from sorted(found, key=closeness)

    def load(self, theme: str) -> Artwork:
        """This can block for as long as the disk does, so never call it from the GTK thread."""
        try:
            for path in self.files(theme):
                if images := decode(read_file(path)):
                    return Artwork(pixmaps=images, symbolic=path.stem.endswith("-symbolic"))
        except (OSError, ValueError):
            pass
        return Artwork()


def closeness(path: Path) -> tuple[int, int]:
    """Prefer vector images, then the smallest one that is sharp at double size."""
    side = 0
    for part in path.parts[-3:-1]:
        if found := re.fullmatch(r"(\d+)(?:x\d+)?(?:@(\d)x?)?", part):
            side = int(found[1]) * int(found[2] or 1)
    if path.suffix == ".svg":
        return 0, abs(side - SIZE) if side else 0
    return (1, side) if side >= SIZE * 2 else (2, -side)


def read_file(path: Path) -> bytes:
    try:
        # Opening a pipe would otherwise wait for a writer.
        with open(path, "rb", opener=lambda name, flags: os.open(name, flags | os.O_NONBLOCK)) as file:
            status = os.fstat(file.fileno())
            if stat.S_ISREG(status.st_mode) and status.st_size <= MAX_FILE:
                return file.read(MAX_FILE)
    except (OSError, ValueError):
        pass
    return b""


@dataclass(frozen=True, slots=True)
class Artwork:
    name: str = ""  # From the icon theme.
    pixmaps: tuple[Pixmap, ...] = ()
    symbolic: bool = False  # Whether to tint the pixmaps.

    def __bool__(self) -> bool:
        return bool(self.name or self.pixmaps)

    @classmethod
    def themed(cls, name: str) -> Artwork:
        for choice in names(name):
            if Gtk.IconTheme.get_default().has_icon(choice):
                return cls(name=choice)
        return cls()


class ArtworkImage(Gtk.Image):
    def __init__(self, size: int, fallback: str = FALLBACK) -> None:
        super().__init__()
        self.size, self.fallback = size, fallback
        self.artwork: Artwork | None = None
        self.mask: cairo.ImageSurface | None = None
        self.connect("notify::scale-factor", lambda *_: self.refresh())

    def display(self, artwork: Artwork) -> None:
        if self.artwork != artwork:
            self.artwork = artwork
            self.refresh()

    def refresh(self) -> None:
        if self.artwork is None:
            return
        self.mask = None
        if images := self.artwork.pixmaps:
            scale = self.get_scale_factor()
            wanted = self.size * scale
            best = next((p for p in images if max(p.width, p.height) >= wanted), images[-1])
            if pixbuf := best.render(wanted):
                surface = Gdk.cairo_surface_create_from_pixbuf(pixbuf, scale, None)
                self.set_from_surface(surface)
                self.mask = surface if self.artwork.symbolic else None
                return
        if name := self.artwork.name or self.fallback:
            self.set_from_gicon(Gio.ThemedIcon.new(name), Gtk.IconSize.MENU)
            self.set_pixel_size(self.size)
        else:
            self.clear()

    def do_draw(self, cr: cairo.Context) -> bool:
        if self.mask is None:
            return Gtk.Image.do_draw(self, cr)
        # Tint it like GTK tints symbolic icons from the theme.
        scale = self.get_scale_factor()
        width, height = self.mask.get_width() / scale, self.mask.get_height() / scale
        Gdk.cairo_set_source_rgba(cr, self.get_style_context().get_color(self.get_state_flags()))
        x, y = (self.get_allocated_width() - width) / 2, (self.get_allocated_height() - height) / 2
        cr.mask_surface(self.mask, x, y)
        return False


class TrayIcon(Gtk.Overlay):
    """An icon with its emblem."""

    def __init__(self, grid: int = glyphs.STATUS_GRID) -> None:
        super().__init__()
        self.inset = (grid - SIZE) // 2
        self.set_size_request(grid, grid)
        self.set_valign(Gtk.Align.CENTER)
        self.image = ArtworkImage(SIZE)
        self.add(self.image)
        self.emblem: ArtworkImage | None = None

    def display(self, icon: Artwork, emblem: Artwork) -> None:
        self.image.display(icon)
        if emblem and self.emblem is None:
            self.emblem = ArtworkImage(EMBLEM)
            self.emblem.set_halign(Gtk.Align.END)
            self.emblem.set_valign(Gtk.Align.END)
            self.emblem.set_margin_end(self.inset)
            self.emblem.set_margin_bottom(self.inset)
            self.emblem.get_style_context().add_class("emblem")
            self.add_overlay(self.emblem)
        if self.emblem is not None:
            self.emblem.set_visible(bool(emblem))
            if emblem:
                self.emblem.display(emblem)
