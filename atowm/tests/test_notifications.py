import unittest
from unittest.mock import Mock

from atowm.notifications.feed import Feed, Notice, Policy


class Notifications(unittest.TestCase):
    def test_visible_time_and_both_stack_edges(self) -> None:
        feed = Feed(Policy(visible=2, timeout=5), Mock())
        items = [Notice("Build", str(i), "") for i in range(4)]
        a, b, c, d = [feed.push(item) for item in items]
        self.assertEqual((feed.visible, feed.offset, feed.below), ([a, b], 0, 2))
        self.assertFalse(feed.tick(2))
        feed.scroll(1)
        self.assertEqual((feed.visible, feed.offset, feed.below), ([b, c], 1, 1))
        self.assertTrue(feed.tick(3))
        self.assertEqual(feed.visible, [c, d])
        self.assertEqual([item.remaining for item in items], [3, 0, 2, 5])
        feed.scroll(-10)
        self.assertEqual(feed.visible, [a, c])
        feed.tick(5)
        self.assertEqual(feed.visible, [d])
        self.assertEqual(list(feed.history), [a, b, c, d])

    def test_replace_limit_and_transient(self) -> None:
        closed = Mock()
        feed = Feed(Policy(visible=1, limit=2), closed)
        a = feed.push(Notice("Build", "Start", ""))
        b = feed.push(Notice("Chat", "Reply", ""))
        self.assertEqual(a, feed.push(Notice("Build", "Done", ""), a))
        self.assertEqual(feed.queue, [a, b])
        c = feed.push(Notice("Mail", "Message", "", transient=True, timeout_ms=500))
        closed.assert_called_once_with(b, 1)
        self.assertEqual(feed.queue, [a, c])
        feed.scroll(1)
        feed.tick(0.5)
        closed.assert_called_with(c, 1)
        self.assertEqual(feed.visible, [a])
        feed.remove(a)
        closed.assert_called_with(a, 2)
        self.assertFalse(feed.history)

    def test_dialog_errors_replace_only_internal_notices(self) -> None:
        closed = Mock()
        feed = Feed(Policy(), closed)
        ident = feed.push(Notice("atowm", "Launch failed", "Missing command", internal=True))
        other = feed.push(Notice("App", "Update", ""), ident, preview=False)
        self.assertNotEqual(other, ident)
        update = Notice("atowm", "Launch failed", "Invalid command", internal=True)
        self.assertEqual(feed.push(update, ident), ident)
        self.assertEqual(feed.visible, [ident])
        feed.remove(ident)
        closed.assert_not_called()

    def test_workspace_notices_are_separate_from_dbus(self) -> None:
        closed = Mock()
        feed = Feed(Policy(), closed)
        a = feed.push(Notice("Workspace", "Deploy", "", task="alpha"))
        b = feed.push(Notice("App", "Update", ""), a, preview=False)
        self.assertNotEqual(a, b)
        self.assertEqual(feed.queue, [a])
        feed.remove(a)
        closed.assert_not_called()
        with self.assertRaises(ValueError):
            Policy(visible=3, limit=2)
