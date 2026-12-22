import json
import unittest
from collections.abc import AsyncIterator
from concurrent.futures import Future
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from atowm.autocomplete import Autocomplete, Completion
from atowm.codex.client import Server
from atowm.ui.bindings import GLib
from atowm.ui.debounce import Debounced


class Completions(unittest.TestCase):
    def test_plain_completion_needs_no_project_fields_and_respects_threshold(self) -> None:
        server = AsyncMock(spec=Server)
        server.call.return_value = {"thread": {"id": "t"}, "turn": {"id": "u"}}
        server.answer.return_value = json.dumps({"suffix": " release notes", "confidence": 0.8})

        @asynccontextmanager
        async def connect(cwd: Path) -> AsyncIterator[Server]:
            yield server

        with patch("atowm.codex.client.app_server", connect):
            engine = Autocomplete(minConfidence=0.8)
            self.assertEqual(engine.complete("Write", Path.cwd()), Completion(" release notes", {}))
            turn = server.call.call_args.args[0]["params"]
            self.assertEqual(set(turn["outputSchema"]["properties"]), {"suffix", "confidence"})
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
            preview.start()
            self.assertIsNone(preview.in_flight("abc"))
            first.set_result("A")
            deliver.assert_not_called()
            self.assertIs(preview.in_flight("abc"), last)
            self.assertEqual([c.args[1] for c in pool.submit.call_args_list], ["a", "abc"])
            last.set_result("ABC")
            deliver.assert_called_once_with(last)
            preview.schedule("more")
            preview.cancel()
            preview.start()
            self.assertEqual(pool.submit.call_count, 2)
