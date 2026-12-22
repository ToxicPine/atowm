import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from atowm_common import icons
from atowm_common.desktop import GioUnix
from atowm_remote.icons import Artwork, GdkPixbuf, fetch
from atowm_remote.server import catalogue, handle


@unittest.skipIf(sys.platform == "darwin", "macOS has bundles instead of desktop entries")
class Icons(unittest.TestCase):
    def test_file_icon_is_resolved_only_from_the_menu_and_tracks_replacements(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            entry = Path(folder) / "example.desktop"
            path = Path(folder) / "wide icon.png"
            entry.write_text(
                f"[Desktop Entry]\nType=Application\nName=Example\nExec=true\nIcon={path}\n"
            )
            app = GioUnix.DesktopAppInfo.new_from_filename(str(entry))
            assert app and (desktop := app.get_id())
            self.assertIsNone(Artwork().lookup(app))
            image = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 2, 1)
            assert image
            image.fill(0x1288FFFF)
            image.savev(str(path), "png", [], [])
            with (
                patch("atowm_remote.server.installed", return_value=[app]),
                patch("atowm_remote.icons.installed", return_value=[app]),
            ):
                with patch("atowm_remote.icons.render") as render:
                    revision = str(handle(dict(op="list"))["revision"])
                    check = dict(op="list", revision=revision)
                    self.assertNotIn("apps", handle(check))
                    (row,) = catalogue()
                    self.assertTrue(icons.KEY.fullmatch(row["icon"]))
                    self.assertEqual(fetch(str(path)), {})
                    render.assert_not_called()
                decoded = icons.unpack(fetch(desktop)[row["icon"]])
                assert decoded
                pixels = decoded.pixels
                self.assertEqual(pixels[:4], bytes(4))
                center = icons.SIZE * icons.SIZE * 2
                self.assertEqual(pixels[center : center + 4], b"\x12\x88\xff\xff")
                # Changing only artwork invalidates the list, even though
                # neither the desktop entry nor its Icon field changed.
                image.fill(0x880011FF)
                image.savev(str(path), "png", [], [])
                self.assertIn("apps", handle(check))
                path.write_text("broken image")
                self.assertNotEqual(catalogue()[0]["icon"], row["icon"])
                self.assertEqual(fetch(desktop), {})
                path.unlink()
                self.assertEqual(catalogue()[0]["icon"], "")

    def test_menu_without_gtk_and_directory_only_check(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            entry = Path(folder) / "text.desktop"
            entry.write_text("[Desktop Entry]\nType=Application\nName=Text\nExec=true\nIcon=editor\n")
            app = GioUnix.DesktopAppInfo.new_from_filename(str(entry))
            with (
                patch("atowm_remote.server.installed", return_value=[app]) as scan,
                patch("atowm_remote.icons.Artwork", side_effect=ValueError("Missing typelib")),
            ):
                self.assertEqual(handle(dict(op="list", path=folder, check_only="1")), {"status": "ok"})
                scan.assert_not_called()
                (row,) = catalogue()
                self.assertEqual((row["name"], row["icon"]), ("Text", ""))

    def test_batch_limit(self) -> None:
        with self.assertRaises(ValueError):
            fetch("\n".join(str(i) for i in range(icons.BATCH + 1)))
