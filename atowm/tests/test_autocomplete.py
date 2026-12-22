import json
import unittest
from collections.abc import AsyncIterator
from concurrent.futures import Future
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from atowm.autocomplete import Autocomplete, Completion
from atowm.codex.client import Server, SignedOut
from atowm.ui.bindings import GLib
from atowm.ui.debounce import Debounced


class Completions(unittest.TestCase):
    def test_signed_out_server_never_receives_the_draft(self) -> None:
        server = Server(Mock(), Mock())
        call = AsyncMock(side_effect=[{}, {"requiresOpenaiAuth": True, "account": None}])

        @asynccontextmanager
        async def connect(cwd: Path, home: str | None) -> AsyncIterator[Server]:
            yield server

        with (
            patch("atowm.codex.client.app_server", connect),
            patch.object(server, "call", call),
            patch.object(server, "send", AsyncMock()),
            self.assertRaises(SignedOut),
        ):
            Autocomplete().complete("Private draft", Path.cwd())
        self.assertEqual(
            [c.args[0]["method"] for c in call.await_args_list], ["initialize", "account/read"]
        )

    def test_plain_completion_needs_no_project_fields_and_respects_threshold(self) -> None:
        server = AsyncMock(spec=Server)
        server.call.return_value = {"thread": {"id": "t"}, "turn": {"id": "u"}}
        server.answer.return_value = json.dumps({"suffix": " release notes", "confidence": 0.8})

        @asynccontextmanager
        async def connect(cwd: Path, home: str | None) -> AsyncIterator[Server]:
            yield server

        with patch("atowm.codex.client.app_server", connect):
            engine = Autocomplete(minConfidence=0.8)
            self.assertEqual(engine.complete("Write", Path.cwd()), Completion(" release notes", {}))
            self.assertEqual(Autocomplete().complete("Write", Path.cwd()).suffix, "")
            server.answer.return_value = '{"suffix":" surprise","confidence":true}'
            with self.assertRaisesRegex(ValueError, "confidence"):
                engine.complete("Write", Path.cwd())

    def test_only_the_latest_draft_is_delivered_and_dismissal_cancels_pending_edits(self) -> None:
        pool, deliver = Mock(), Mock()
        first, last = Future[str](), Future[str]()
        pool.submit.side_effect = [first, last]
        preview = Debounced(pool, 310, str.upper, deliver)
        with (
            patch.object(GLib, "timeout_add", return_value=1) as timer,
            patch.object(GLib, "source_remove"),
            patch.object(GLib, "idle_add", side_effect=lambda callback, result: callback(result)),
        ):
            preview.schedule("a")
            timer.assert_called_once_with(310, preview.start)
            preview.start()
            preview.schedule("ab")
            preview.start()
            preview.schedule("abc")
            preview.flush("abc")
            first.set_result("A")
            deliver.assert_not_called()
            preview.flush("abc")
            self.assertEqual([c.args[1] for c in pool.submit.call_args_list], ["a", "abc"])
            last.set_result("ABC")
            deliver.assert_called_once_with(last)
            preview.schedule("more")
            preview.cancel()
            preview.start()
            self.assertEqual(pool.submit.call_count, 2)

    def test_relogin_does_not_reuse_the_previous_accounts_answer(self) -> None:
        pool, deliver = Mock(), Mock()
        old, new = Future[str](), Future[str]()
        pool.submit.side_effect = [old, new]
        preview = Debounced(pool, 310, str.upper, deliver)
        with patch.object(GLib, "idle_add", side_effect=lambda callback, result: callback(result)):
            preview.flush("draft")
            preview.invalidate()
            preview.flush("draft")
            old.set_result("stale")
            deliver.assert_not_called()
            new.set_result("current")
            deliver.assert_called_once_with(new)


class TurnErrors(unittest.IsolatedAsyncioTestCase):
    async def test_only_authentication_errors_require_sign_in(self) -> None:
        server = Server(Mock(), Mock())
        error = dict(
            message="Upstream error", codexErrorInfo={"httpConnectionFailed": {"httpStatusCode": 401}}
        )
        turn = dict(id="u", status="failed", error=error)
        event = dict(method="turn/completed", params=dict(threadId="t", turn=turn))
        with patch.object(server, "receive", AsyncMock(return_value=event)):
            with self.assertRaisesRegex(SignedOut, "Sign in to Codex"):
                await server.answer("t", "u")
            turn["error"] = dict(message="Too many requests", codexErrorInfo="usageLimitExceeded")
            with self.assertRaisesRegex(ValueError, "Too many requests"):
                await server.answer("t", "u")
