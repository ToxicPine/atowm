import unittest
from concurrent.futures import Future, ThreadPoolExecutor
from unittest.mock import Mock, patch

from atowm.reading import Ready
from atowm.status import login
from atowm.status.login import Action, SessionActions
from atowm.ui.bindings import GLib


class SessionRequests(unittest.TestCase):
    def test_capabilities_and_interactive_requests(self) -> None:
        for action, method in (
            (Action.SUSPEND, "Suspend"),
            (Action.REBOOT, "Reboot"),
            (Action.POWER_OFF, "PowerOff"),
        ):
            with patch.object(login.dbus, "call") as bus:
                bus.return_value = GLib.Variant("(s)", ("challenge",))
                self.assertEqual(login.capability(action), "challenge")
                bus.assert_called_once_with(
                    login.SERVICE,
                    login.PATH,
                    login.MANAGER,
                    "Can" + method,
                    None,
                    "(s)",
                    timeout_ms=3000,
                )
                login.perform(action)
                self.assertEqual(bus.call_args.args[3], method)
                self.assertEqual(bus.call_args.args[4].unpack(), (True,))
                self.assertEqual(bus.call_args.args[5], "()")

    def test_fail_closed_and_keep_logout_local(self) -> None:
        with patch.object(login.dbus, "call") as bus:
            bus.return_value = GLib.Variant("(s)", ("na",))
            self.assertIsNone(login.capability(Action.SUSPEND))
            for answer, error in (("no", PermissionError), ("unexpected", ValueError)):
                bus.return_value = GLib.Variant("(s)", (answer,))
                with self.assertRaises(error):
                    login.capability(Action.POWER_OFF)
            bus.reset_mock()
            with patch.object(login.sway, "command") as command:
                login.perform(Action.LOGOUT)
                command.assert_called_once_with("exit")
            bus.assert_not_called()

    def test_nested_session_cannot_request_host_power_actions(self) -> None:
        pool = Mock(spec=ThreadPoolExecutor)
        with patch.dict("os.environ", ATOWM_NESTED="1"):
            session = SessionActions(pool, Mock())
        self.assertFalse(session.capabilities)
        for action in login.METHODS:
            self.assertFalse(session.available(action))
            session.request(action)
        pool.submit.assert_not_called()

    def test_submission_failure_leaves_session_idle(self) -> None:
        pool = Mock(spec=ThreadPoolExecutor)
        pool.submit.side_effect = RuntimeError("Executor stopped")
        report = Mock()
        session = SessionActions(pool, report)
        session.request(Action.LOGOUT)
        self.assertFalse(session.busy)
        report.assert_called_once_with("Could not log out", "Executor stopped")

    def test_no_stale_or_queued_requests(self) -> None:
        pool = Mock(spec=ThreadPoolExecutor)
        report = Mock()
        session = SessionActions(pool, report)
        session.request(Action.SUSPEND)
        pool.submit.assert_not_called()
        report.assert_called_once()
        device = session.capabilities[Action.SUSPEND]
        device.publish(Ready("yes"))
        session.request(Action.SUSPEND)
        session.request(Action.LOGOUT)
        pool.submit.assert_called_once_with(login.perform, Action.SUSPEND)
        failure = Future[None]()
        failure.set_exception(PermissionError())
        with patch.object(device, "refresh") as refresh:
            session.done(Action.SUSPEND, failure)
            refresh.assert_called_once()
        self.assertFalse(session.busy)
        report.assert_called_with("Could not suspend", "Permission needed")
