"""Controller shutdown across IPC failures and asynchronous window events."""

import unittest
from concurrent.futures import Future
from unittest.mock import Mock, patch

from atowm.model import Task
from atowm.session import sway
from atowm.session.cooperative import Cooperative
from atowm.ui.bindings import GLib
from atowm_common.protocol import OutcomeUnknown


class CooperativeClose(unittest.TestCase):
    def setUp(self) -> None:
        self.task = Task("123456789abc", "Editor", "/tmp", "/tmp", [])
        self.shell = Mock(closing={}, pending={}, placements=set(), viewers={})
        self.shell.can_close.return_value = True
        self.shell.launching.return_value = False
        self.job = Cooperative(self.shell, self.task, Mock(pid=1, returncode=None))
        self.windows = [sway.Node(type="con", id=i, pid=i) for i in range(1, 4)]
        root = sway.Node(type="workspace", name=sway.workspace(self.task), nodes=self.windows)
        self.enterContext(patch.object(sway, "query", return_value=root))
        self.edit = self.enterContext(patch.object(sway, "edit"))

    def test_begin_retries_only_definite_rejections(self) -> None:
        # Window 2 rejects the first request. Window 3 opens a dialog. The
        # retry to 2 loses its reply, so a third begin must send nothing.
        self.edit.side_effect = [ValueError("locked"), None, OutcomeUnknown("lost")]
        with self.assertRaisesRegex(ValueError, "locked"):
            self.job.begin()
        self.windows.append(sway.Node(type="con", id=4, pid=3))
        with self.assertRaises(OutcomeUnknown):
            self.job.begin()
        self.job.begin()
        for call, ident in zip(self.edit.call_args_list, (2, 3, 2), strict=True):
            self.assertIn(f"con_id={ident} ", call.args[0])

    def test_begin_after_failed_force_skips_explicit_close_and_its_dialog(self) -> None:
        self.edit.side_effect = [ValueError("shared"), None, None]
        with self.assertRaisesRegex(ValueError, "shared"):
            self.job.finish(force=True)
        self.job.request(2)
        self.windows.append(sway.Node(type="con", id=4, pid=2))
        self.job.begin()
        self.assertIn("con_id=3 ", self.edit.call_args.args[0])

    def test_force_refuses_remote_viewers_before_disconnecting_any_client(self) -> None:
        self.shell.viewers["remote"] = (Mock(), Mock(pid=3))
        with self.assertRaisesRegex(ValueError, "remote"):
            self.job.finish(force=True)
        self.edit.assert_not_called()
        self.assertFalse(self.shell.closing)

    def test_force_after_arming_and_status_waiters_see_the_same_transition(self) -> None:
        del self.windows[1:]
        self.job.begin()
        self.job.finish(force=False)
        self.windows.append(sway.Node(type="con", id=4, pid=4))
        with (
            patch.object(GLib, "timeout_add", side_effect=[1, 2, 3]),
            patch.object(GLib, "source_remove"),
        ):
            before = self.job.status(5)
            forced = self.job.finish(force=True)
            after = self.job.status(5)
            assert isinstance(before, Future) and forced and isinstance(after, Future)
            self.assertIs(self.job.finish(force=True), forced)
            self.edit.assert_called_once()
            self.assertIn("atowm_close force", self.edit.call_args.args[0])
            self.windows.pop()
            self.job.changed()
            self.assertIsNone(forced.result(timeout=0))
            for waiter in (before, after):
                self.assertEqual(
                    waiter.result(timeout=0),
                    {
                        "state": "armed",
                        "ready": True,
                        "remaining": [],
                        "pending": [],
                    },
                )
