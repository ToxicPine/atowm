"""Deterministic main-context delivery of Sway replies and keyboard bindings."""

import threading
import unittest
from collections.abc import Callable
from queue import Queue
from unittest.mock import Mock, patch

from atowm.session import sway
from atowm.session.desktops import Desktops
from atowm.session.shell import Shell
from atowm.ui.bindings import GLib


class DesktopUpdates(unittest.TestCase):
    def setUp(self) -> None:
        self.main = threading.get_ident()
        self.deliver = Queue[Callable[[], None]]()

        def idle(callback: Callable[..., None], *args: object) -> None:
            self.deliver.put(lambda: callback(*args))

        self.enterContext(patch.object(GLib, "idle_add", idle))
        self.applied, self.action, self.report = Mock(), Mock(), Mock()
        self.model = Desktops(self.applied, self.action, self.report)
        self.addCleanup(self.model.stop)
        self.shell = Mock(desktops=self.model, action=self.action, guide=None)

    def finish(self) -> None:
        self.deliver.get(timeout=5)()

    def test_burst_followed_by_binding_waits_for_last_focus(self) -> None:
        calls: list[object] = []

        def applied(desktops: list[sway.Node], force: bool) -> bool:
            calls.append(desktops)
            return True

        self.applied.side_effect = applied
        self.action.side_effect = calls.append

        def read(kind: str) -> list[sway.Node]:
            self.assertNotEqual(threading.get_ident(), self.main)
            return [sway.Node(id=query.call_count, focused=True)]

        with patch.object(sway, "query", side_effect=read) as query:
            self.model.focused(2)
            for _ in range(100):
                self.model.refresh()
            Shell.binding(self.shell, "close-workspace")
            self.finish()
            self.assertFalse(calls)
            self.finish()
            self.assertEqual(calls, [[{"id": 2, "focused": True}], "close-workspace"])
            self.assertEqual(query.call_count, 2)

    def test_privacy_shortcut_cancels_only_unfinished_browsing(self) -> None:
        actions: list[str] = []
        self.action.side_effect = actions.append
        with patch.object(sway, "query", return_value=[{"id": 1, "focused": True}]):
            self.model.focused(1)
            for key in ("workspace-next", "super-release", "panes", "guide-next", "microphone"):
                Shell.binding(self.shell, key)
            self.assertEqual(actions, ["microphone"])
            self.finish()
            self.assertEqual(actions, ["microphone", "workspace-next", "super-release"])

    def test_visible_guide_and_global_keys_do_not_wait_for_a_refresh(self) -> None:
        actions: list[str] = []
        self.action.side_effect = actions.append
        with patch.object(sway, "query", return_value=[{"id": 1, "focused": True}]):
            self.model.focused(1)
            self.shell.guide = Mock()
            for key in ("guide-next", "2", "super-release"):
                Shell.binding(self.shell, key)
            Shell.binding(self.shell, "sidebar")
            Shell.binding(self.shell, "hide-notifications")
            Shell.binding(self.shell, "controls")
            self.assertEqual(
                actions, ["guide-next", "2", "super-release", "sidebar", "hide-notifications"]
            )
            self.finish()
            self.assertEqual(actions[-1], "controls")

    def test_continuous_changes_publish_before_the_next_query(self) -> None:
        order: list[str] = []

        def query(kind: str) -> list[sway.Node]:
            order.append("query")
            return [sway.Node(id=1, focused=True)]

        def apply(desktops: list[sway.Node], force: bool) -> bool:
            order.append("apply")
            return True

        self.applied.side_effect = apply
        with patch.object(sway, "query", side_effect=query):
            self.model.refresh()
            self.model.refresh()
            self.finish()
            self.model.refresh()
            self.finish()
            self.finish()
        self.assertEqual(order, ["query", "query", "apply", "query", "apply"])

    def test_intervening_focus_cannot_retarget_a_shortcut(self) -> None:
        with patch.object(sway, "query", return_value=[{"id": 2, "focused": True}]):
            self.model.focused(1)
            Shell.binding(self.shell, "close-workspace")
            self.model.focused(2)
            Shell.binding(self.shell, "controls")
            self.finish()
            self.finish()
            self.action.assert_called_once_with("controls")
            self.model.focused(3)
            Shell.binding(self.shell, "close-workspace")
            self.finish()
            self.action.assert_called_once_with("controls")

    def test_failed_shortcut_reports_once_and_aborts_dependent_keys(self) -> None:
        self.action.side_effect = TimeoutError("Sway IPC timed out")
        with patch.object(sway, "query", return_value=[{"id": 1, "focused": True}]):
            self.model.focused(1)
            Shell.binding(self.shell, "panes")
            Shell.binding(self.shell, "2")
            self.finish()
        self.action.assert_called_once_with("panes")
        self.report.assert_called_once_with("Could not run shortcut", "Sway IPC timed out")
        self.report.reset_mock()
        Shell.binding(self.shell, "tab")
        self.report.assert_called_once_with("Could not run shortcut", "Sway IPC timed out")

    def test_unavailable_actions_are_reported_and_never_open_a_terminal(self) -> None:
        shell = self.shell
        shell.form = shell.prompt = shell.help = shell.clipboard = None
        shell.open_dialog = lambda *args: Shell.open_dialog(shell, *args)
        shell.perform = lambda action: Shell.perform(shell, action)
        self.action.side_effect = lambda *args: Shell.action(shell, *args)
        self.model.dispatch("histroy", "terminal")
        self.report.assert_called_once_with("Could not run shortcut", "Unknown action “histroy”.")
        self.model.dispatch("clipboard")
        self.report.assert_called_with("Could not run shortcut", "Clipboard history is off.")
        shell.open_terminal.assert_not_called()

        # Help closes first, then runs the action from its exit animation.
        self.report.reset_mock()
        shell.help = Mock()
        self.model.dispatch("histroy")
        self.report.assert_not_called()
        resume = shell.help.dismiss.call_args.kwargs["after"]
        shell.help = None
        resume()
        self.report.assert_called_once_with("Could not run shortcut", "Unknown action “histroy”.")

    def test_no_focus_cannot_target_the_previous_or_next_workspace(self) -> None:
        self.applied.side_effect = [True, False, True]
        with patch.object(
            sway, "query", side_effect=[[{"id": 1, "focused": True}], [], [{"id": 2, "focused": True}]]
        ):
            self.model.sync(True)
            self.model.refresh()
            Shell.binding(self.shell, "close-workspace")
            self.finish()
            Shell.binding(self.shell, "close-workspace")
            self.finish()
            self.action.assert_not_called()
            Shell.binding(self.shell, "controls")
            self.action.assert_called_once_with("controls")

    def test_readback_preserves_waiting_shortcuts_only_for_the_same_focus(self) -> None:
        with patch.object(sway, "query", return_value=[{"id": 2, "focused": True}]):
            self.model.focused(2)
            Shell.binding(self.shell, "switch")
            self.model.sync(True)
            self.finish()
            self.action.assert_called_once_with("switch")
            self.model.focused(1)
            Shell.binding(self.shell, "close-workspace")
            self.model.sync(True)
            self.finish()
            self.action.assert_called_once_with("switch")

    def test_explicit_readback_and_stop_supersede_older_reads(self) -> None:
        with patch.object(sway, "query", return_value=[{"id": 1}]):
            self.model.refresh()
            self.model.supersede()
            self.finish()
            self.model.refresh()
            self.model.stop()
            self.finish()
            self.applied.assert_not_called()

    def test_failure_never_replays_shortcut_against_later_focus(self) -> None:
        with (
            patch.object(sway, "query", side_effect=[TimeoutError("slow"), [{"id": 2}]]),
            patch.object(GLib, "timeout_add_seconds", return_value=3),
        ):
            self.model.focused(1)
            Shell.binding(self.shell, "close-workspace")
            self.finish()
            self.report.assert_called_once()
            Shell.binding(self.shell, "camera")
            Shell.binding(self.shell, "super-release")
            self.action.assert_called_once_with("camera")
            self.assertIsNone(self.model.read)
            self.model.retry_read()
            self.finish()
            self.applied.assert_called_once_with([{"id": 2}], False)
            self.action.assert_called_once_with("camera")


class ClosingEvents(unittest.TestCase):
    def test_no_close_poll_or_second_kill_while_client_is_deciding(self) -> None:
        from atowm.model import Task
        from atowm.session.closing import Closing

        shell = Mock()
        task = Task("123456789abc", "Editor", "/tmp", "/tmp", ["editor"])
        shell.pending = {}
        shell.launching.return_value = False
        job = Closing(shell, task)
        shell.closing = {task.id: job}
        window = {"id": 42, "pid": 1}
        with (
            patch.object(sway, "subtree", return_value={"nodes": [window]}),
            patch.object(sway, "command") as command,
            patch.object(GLib, "timeout_add", side_effect=[1, 2, 3, 4]) as timer,
            patch.object(GLib, "source_remove") as remove,
        ):
            job.start()
            self.assertFalse(job.check())
            self.assertGreater(timer.call_args.args[0], 9000)
            job.changed()
            job.changed()
            remove.assert_called_once_with(2)
            self.assertEqual(timer.call_count, 3)
            self.assertFalse(job.check())
            command.assert_called_once_with('[con_id=42 workspace="^atowm-123456789abc$"] kill')
            shell.catalogue.close.assert_not_called()
            job.stop()
            remove.assert_called_with(4)

    def test_window_mapping_during_final_switch_preserves_the_workspace(self) -> None:
        from atowm.model import Task
        from atowm.session.closing import Closing

        shell = Mock(closing={})
        shell.launching.return_value = False
        task = Task("123456789abc", "Editor", "/tmp", "/tmp", [])
        tree = sway.Node(nodes=[])
        with (
            patch.object(sway, "subtree", return_value=tree),
            patch.object(sway, "switch", side_effect=lambda _: tree["nodes"].append(sway.Node(pid=22))),
        ):
            Closing(shell, task, requested=True).check()
        shell.catalogue.close.assert_not_called()
        shell.control.forget.assert_not_called()
