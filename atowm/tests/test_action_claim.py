"""A terminal can race another terminal or an interrupted host cleanup."""

import asyncio
import os
import tempfile
import unittest
from collections.abc import Callable, Coroutine
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from typing import Any
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from atowm.codex.client import Server
from atowm.workspaces import action_claim


class Claims(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(action_claim, "ROOT", self.root))
        self.session = str(uuid4())
        action_claim.track(self.session)

    def test_two_terminals_cannot_both_start_the_prompt(self) -> None:
        ready = Barrier(2, timeout=3)

        def claim() -> bool:
            ready.wait()
            return action_claim.claim(self.session)

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.submit(claim), pool.submit(claim)
            self.assertCountEqual([first.result(), second.result()], [True, False])

    def test_lost_archive_reply_and_failed_restore_keep_the_chat_recoverable(self) -> None:
        server = AsyncMock(spec=Server)
        active = dict(thread=dict(path="/sessions/chat.jsonl", turns=[]))
        archived = dict(thread=dict(path="/archived_sessions/chat.jsonl", turns=[]))
        server.call.side_effect = [
            active,
            TimeoutError("Lost archive reply"),
            archived,
            TimeoutError("Cannot restore"),
            archived,
            {},
        ]

        def run[T](
            cwd: Path, operation: Callable[[Server], Coroutine[Any, Any, T]], *, timeout: int
        ) -> T:
            return asyncio.run(operation(server))

        os.utime(self.root / "pending" / self.session, (0, 0))
        with patch.object(action_claim, "run", run):
            with self.assertLogs(level="WARNING"):
                action_claim.collect()
            with self.assertRaisesRegex(TimeoutError, "Cannot restore"):
                action_claim.claim(self.session)
            self.assertTrue(action_claim.claim(self.session))
            self.assertFalse(action_claim.claim(self.session))
