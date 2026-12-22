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

    def test_only_a_close_of_the_last_window_explains_a_later_disconnect(self) -> None:
        for result in ("last", "gone", "other", CloseError()):
            with self.subTest(result=result):
                state = Lifecycle(starting=False)
                state.request_close()
                state.request_close()
                self.assertIsNone(state.take_close())
                state.live()
                self.assertIsNotNone(state.take_close())
                state.request_close()
                self.assertIsNone(state.take_close())
                state.retry(pending=False)
                state.replied(result)
                if result == "gone":
                    self.assertEqual(state.phase, "gone")
                else:
                    state.live()
                self.assertIsNone(state.take_close())
                self.assertEqual(state.expected, result in ("last", "gone"))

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
