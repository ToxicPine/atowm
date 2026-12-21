import unittest

from atowm_viewer.client import Lookup
from atowm_viewer.lifecycle import CloseError, Lifecycle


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
        for result in ("other", CloseError()):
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

    def test_receipt_may_precede_the_reply_and_never_matches_a_new_close(self) -> None:
        state = Lifecycle(starting=False)
        state.live()
        state.request_close()
        first = state.take_close()
        assert first
        key = first.key
        state.reconcile(Lookup("close", key))
        self.assertEqual(first.phase, "sending")
        result = Lookup("close", key, {"status": "ok", "last_window": True})
        state.reconcile(result)
        self.assertTrue(state.expected)
        state.request_close()
        second = state.take_close()
        assert second
        self.assertNotEqual(second.key, key)
        second.phase = "waiting"
        state.reconcile(result)
        state.request_close()
        self.assertIs(state.pending, second)
        self.assertIsNone(state.take_close())
        state.reconcile(Lookup("close", second.key, {"status": "pending"}))
        self.assertIs(state.pending, second)
        state.reconcile(Lookup("close", second.key, {"status": "ok", "last_window": False}))
        self.assertIsNone(state.close)
        self.assertFalse(state.expected)

    def test_missing_or_refused_close_is_distinct_from_transport_loss(self) -> None:
        for packet, reason in [
            (None, ""),
            ({"status": "unknown"}, ""),
            ({"status": "error", "error": "No focus"}, "No focus"),
        ]:
            state = Lifecycle(starting=False)
            state.live()
            state.request_close()
            request = state.take_close()
            assert request
            request.phase = "waiting"
            for _ in range(3):
                state.retry(pending=False)
                state.live()
                self.assertIs(state.pending, request)
                self.assertIsNone(state.take_close())
            state.reconcile(Lookup("close", request.key, packet))
            self.assertEqual(state.close, CloseError(reason))
            self.assertFalse(state.expected)

    def test_only_one_receipt_check_at_a_time_with_backoff_per_close(self) -> None:
        state = Lifecycle(starting=False)
        state.live()
        state.request_close()
        request = state.take_close()
        assert request
        self.assertIsNone(request.schedule())
        for delay in (2, 4, 8, 15, 15):
            request.phase = "waiting"
            self.assertEqual(request.schedule(), delay)
            self.assertIsNone(request.schedule())
            state.request_close()
            self.assertIs(state.pending, request)
        state.replied("other")
        state.request_close()
        next_request = state.take_close()
        assert next_request
        self.assertEqual(next_request.delay, 2)
