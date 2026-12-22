import unittest
from unittest.mock import patch

from atowm.clipboard.history import Clip, History, Policy


def text(value: str) -> Clip:
    clip = Clip.text(value.encode())
    assert clip
    return clip


class ClipboardTests(unittest.TestCase):
    def test_selection_contents(self) -> None:
        for data in (b"", b" \t\n", b"text\x00binary", b"\xff"):
            self.assertIsNone(Clip.text(data))
        payload = "déf\r\n    print('東京')\r\n"
        clip = text(payload)
        self.assertEqual(clip.data, payload.encode())
        self.assertEqual(clip.kind, "Code")
        self.assertTrue(clip.matches(["déf", "東京"]))
        self.assertFalse(clip.matches(["déf", "missing"]))
        self.assertEqual(text("https://example.com/?scope=all").kind, "Link")

    def test_search_beyond_the_headline_tracks_pin_changes(self) -> None:
        value = "x" * 5000 + "Straße\n    東京"
        clip = text(value)
        self.assertLess(len(clip.title), 5000)
        words = ["code", "utf-8", "strasse", "東京", "pinned"]
        self.assertFalse(clip.matches(words))
        clip.pinned = True
        self.assertTrue(clip.matches(words))
        clip.pinned = False
        self.assertFalse(clip.matches(words))
        self.assertEqual(clip.data, value.encode())

    def test_count_bytes_duplicates_and_pins(self) -> None:
        history = History(Policy(limit=3, maxBytes=8))
        a, b, c = text("a"), text("bb"), text("ccc")
        for item in (a, b, c):
            self.assertTrue(history.add(item))
        a.pinned = True
        self.assertTrue(history.add(text("dddd")))
        self.assertEqual([item.data for item in history.items], [b"dddd", b"ccc", b"a"])
        self.assertTrue(history.add(text("a")))
        self.assertTrue(history.items[0].pinned)
        self.assertEqual(len(history.items), 3)
        before = history.items.copy()
        self.assertFalse(history.add(text("12345678")))
        self.assertEqual(history.items, before)
        self.assertTrue(history.add(text("12")))
        self.assertEqual([item.data for item in history.items], [b"12", b"a", b"dddd"])

    def test_pin_capacity_and_expiry(self) -> None:
        history = History(Policy(limit=2, minutes=1))
        a, b = text("a"), text("b")
        for clip in (a, b):
            clip.pinned = True
            history.add(clip)
        self.assertFalse(history.add(text("c")))
        a.pinned = False
        with patch("time.monotonic", return_value=b.stamp + 61):
            self.assertTrue(history.prune())
            self.assertEqual(history.items, [b])
        history.clear()
        self.assertFalse(history.items)

    def test_pending_transfers_do_not_cross_privacy_boundaries(self) -> None:
        history = History(Policy())
        old = text("before")
        history.pause()
        private = text("during")
        self.assertFalse(history.add(private))
        history.pause()
        self.assertFalse(history.add(private))
        self.assertFalse(history.add(old))
        pending = text("pending")
        history.clear()
        self.assertFalse(history.add(pending))
        self.assertTrue(history.add(text("after")))

    def test_failed_offer_leaves_expiry_for_the_next_refresh(self) -> None:
        history = History(Policy(minutes=1, maxBytes=4))
        old, pin = text("a"), text("bbb")
        pin.pinned = True
        history.add(old)
        history.add(pin)
        with patch("time.monotonic", return_value=pin.stamp + 61):
            self.assertFalse(history.add(text("cc")))
            self.assertEqual(history.items, [pin, old])
            self.assertTrue(history.prune())
            self.assertEqual(history.items, [pin])

    def test_slow_image_does_not_jump_a_newer_copy(self) -> None:
        history = History(Policy())
        image = Clip(b"png", "image/png", "Image", "Image")
        latest = text("latest")
        history.add(latest)
        history.add(image)
        self.assertEqual(history.items, [latest, image])

    def test_slow_transfer_cannot_displace_newer_entries(self) -> None:
        older = text("a")
        image = Clip(b"png", "image/png", "Image", "Image")
        latest = text("bb")
        for policy in (Policy(limit=1), Policy(maxBytes=4)):
            history = History(policy)
            history.add(older)
            history.add(latest)
            before = history.items.copy()
            self.assertFalse(history.add(image))
            self.assertEqual(history.items, before)
        history = History(Policy())
        duplicate = text("a")
        history.add(duplicate)
        self.assertFalse(history.add(older))
        self.assertEqual(history.items, [duplicate])

    def test_limits(self) -> None:
        self.assertFalse(Policy().enable)
        with self.assertRaises(ValueError):
            Policy(limit=0)
        with self.assertRaises(ValueError):
            Policy(minutes=0)
        with self.assertRaises(ValueError):
            Policy(maxBytes=0)
