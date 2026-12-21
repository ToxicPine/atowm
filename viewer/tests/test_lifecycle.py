import unittest

from atowm_viewer.lifecycle import Lifecycle, Unconfirmed


class ViewerLifecycle(unittest.TestCase):
    def test_slow_start_and_reconnect_have_different_backoff(self) -> None:
        state = Lifecycle(starting=True)
        self.assertEqual([state.retry(pending=True) for _ in range(3)], [1, 1, 1])
        self.assertEqual(state.phase, "opening")
        state.live()
        self.assertEqual([state.retry(pending=True) for _ in range(6)], [1, 2, 4, 8, 15, 15])
        self.assertEqual(state.phase, "reconnecting")
        state.live()
        self.assertEqual(state.retry(pending=False), 1)

    def test_requests_coalesce_and_accepted_close_survives_reconnects(self) -> None:
        state = Lifecycle(starting=False)
        state.request_close()
        state.request_close()
        self.assertFalse(state.take_close())
        self.assertTrue(state.expected)
        state.live()
        self.assertTrue(state.take_close())
        state.request_close()
        self.assertFalse(state.take_close())
        state.retry(pending=False)
        state.replied("last")
        for _ in range(5):
            state.retry(pending=False)
        state.live()
        self.assertFalse(state.take_close())
        self.assertTrue(state.expected)

    def test_lost_reply_is_never_replayed_and_cannot_hide_a_later_loss(self) -> None:
        state = Lifecycle(starting=False)
        state.live()
        for result in ("other", Unconfirmed("Timeout")):
            state.request_close()
            self.assertTrue(state.take_close())
            state.replied(result)
            state.retry(pending=False)
            state.live()
            self.assertFalse(state.take_close())
            self.assertFalse(state.expected)

    def test_already_gone_finishes_quietly(self) -> None:
        state = Lifecycle(starting=False)
        state.live()
        state.request_close()
        self.assertTrue(state.take_close())
        state.replied("gone")
        self.assertEqual(state.phase, "gone")
        self.assertTrue(state.expected)
