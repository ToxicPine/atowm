import os
import tempfile
import unittest
from pathlib import Path

from atowm.tray.icon import MAX_FILE, MAX_PIXMAP, Source, pixmaps
from atowm.tray.item import Look, plain
from atowm.tray.menu import MAX_ROWS, caption, parse
from atowm.tray.peer import Refresh
from atowm.tray.watcher import ITEM_PATH, address
from atowm.ui.bindings import GdkPixbuf, GLib


class Tray(unittest.TestCase):
    def test_every_toolkit_registers_differently(self) -> None:
        name, path = "org.kde.StatusNotifierItem-7-1", "/org/ayatana/NotificationItem/chat"
        self.assertEqual(address(name, ":1.7"), (name, ITEM_PATH))
        self.assertEqual(address(path, ":1.7"), (":1.7", path))
        self.assertEqual(address(name + path, ":1.7"), (name, path))
        for invalid in ("", "not a name", "/trailing/"):
            with self.subTest(invalid):
                expected = (":1.7", ITEM_PATH) if not invalid else None
                self.assertEqual(address(invalid, ":1.7"), expected)

    def test_pixmaps_skip_bad_sizes_and_stop_at_the_first_large_one(self) -> None:
        def image(side: int, data: bytes | None = None) -> tuple[int, int, bytes]:
            return side, side, bytes(side * side * 4) if data is None else data

        images = [image(256), image(96), image(16), image(24, b"short"), image(0), image(-1), image(32)]
        properties = GLib.Variant("a{sv}", {"IconPixmap": GLib.Variant("a(iiay)", images)})
        self.assertEqual([icon.width for icon in pixmaps(properties, "IconPixmap")], [16, 32, 96])
        self.assertEqual(pixmaps(properties, "AttentionIconPixmap"), ())

    def test_pixmap_bytes_change_from_argb_to_rgba(self) -> None:
        pixel = GLib.Variant(
            "a{sv}", {"IconPixmap": GLib.Variant("a(iiay)", [(1, 1, b"\x80\x01\x02\x03")])}
        )
        (icon,) = pixmaps(pixel, "IconPixmap")
        rendered = icon.render(1)
        assert rendered is not None
        self.assertEqual(rendered.read_pixel_bytes().get_data(), b"\x01\x02\x03\x80")

    def test_icon_files_prefer_symbolic_and_sharp_images(self) -> None:
        with tempfile.TemporaryDirectory() as folder:

            def draw(name: str, side: int) -> str:
                path = Path(folder, name)
                path.parent.mkdir(parents=True, exist_ok=True)
                image = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, side, side)
                assert image is not None
                image.fill(0xFF0000FF)
                image.savev(str(path), "png", [], [])
                return str(path)

            # The image size shows which file was chosen.
            draw("hicolor/16x16/apps/chat.png", 16)
            draw("hicolor/32x32/apps/chat.png", 30)
            draw("hicolor/256x256/apps/chat.png", 256)
            chat = Source("chat", folder).load("Missing")
            self.assertEqual((chat.pixmaps[-1].width, chat.symbolic), (30, False))
            self.assertEqual(chat.pixmaps[-1].data[:4], b"\xff\xff\x00\x00")
            draw("chat-symbolic.png", 16)
            self.assertTrue(Source("chat", folder).load("Missing").symbolic)

            huge = draw("huge.png", MAX_PIXMAP + 1)
            pipe, large = Path(folder, "pipe.png"), Path(folder, "large.png")
            os.mkfifo(pipe)
            large.touch()
            os.truncate(large, MAX_FILE + 1)
            for path in (huge, str(pipe), str(large), folder):
                self.assertFalse(Source(path, "").load("Missing"))

    def test_electron_is_named_by_its_tooltip(self) -> None:
        def look(**extra: GLib.Variant) -> Look:
            ident = GLib.Variant("s", "chat_status_icon_1")
            return Look.read(GLib.Variant("a{sv}", {"Id": ident, "Title": GLib.Variant("s", ""), **extra}), {})

        tip = GLib.Variant("(sa(iiay)ss)", ("", [], "Chat", ""))
        self.assertEqual((look(ToolTip=tip).title, look(ToolTip=tip).tooltip), ("Chat", "Chat"))
        label = look(ToolTip=tip, XAyatanaLabel=GLib.Variant("s", "3 MB/s"))
        self.assertEqual(label.tooltip, "Chat\n3 MB/s")
        self.assertEqual(look().title, "chat")

    def test_menu_size_is_limited_across_submenus(self) -> None:
        def row(*children: GLib.Variant) -> GLib.Variant:
            return GLib.Variant("(ia{sv}av)", (1, {}, children))

        root = parse(row(*(row(*(row() for _ in range(MAX_ROWS // 2))) for _ in range(4))))
        self.assertEqual(sum(1 + len(node.children or ()) for node in root.children or ()), MAX_ROWS)

    def test_changes_during_a_read_cause_one_more_read(self) -> None:
        reads: list[None] = []
        refresh = Refresh(lambda: reads.append(None), 1)
        refresh.start()
        refresh.request()
        refresh.request()
        self.assertFalse(refresh.timer)
        refresh.finish()
        while refresh.timer:
            GLib.MainContext.default().iteration(True)
        self.assertEqual(len(reads), 2)
        refresh.finish()
        self.assertFalse(refresh.timer)

    def test_application_text_is_never_markup(self) -> None:
        self.assertEqual(caption("_Save__as _file"), "Save_as file")
        self.assertEqual(plain("<b>Sync</b><br/>3 &lt; 5 files"), "Sync\n3 < 5 files")
        self.assertEqual(plain("1 < 2"), "1 < 2")
