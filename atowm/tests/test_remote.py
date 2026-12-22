import json
import os
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from atowm.__main__ import on_remote
from atowm.model import Catalogue, Launch, Task, terminal_command
from atowm.scopes.control import Control
from atowm_viewer import Target
from atowm_viewer.reports import reports


class Remote(unittest.TestCase):
    def test_recovery_accounts_include_history_and_deduplicate_projects(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            state = Catalogue(Path(folder))
            state.projects = ["/local", "ssh://-invalid", "ssh://lab/one", "ssh://lab/two"]
            state.add_remote(Task.for_remote("saved", "ssh://me@lab:2222/work"))
            state.add(Task.for_remote("open", "ssh://other"))
            state.remember(Launch.from_task(Task.for_remote("past", "ssh://old/path")))
            self.assertEqual(
                state.remote_endpoints(),
                {Target.parse("ssh://" + name) for name in ("lab", "me@lab:2222", "other", "old")},
            )

    def test_persistence(self) -> None:
        uri = "ssh://me@DevBox:2222/work/space here"
        target = Target.parse(uri)
        with tempfile.TemporaryDirectory() as folder:
            state = Catalogue(Path(folder))
            task = Task("saved", "lab", uri, str(Path.home()), ["kitty"])
            state.add(task, register=True)
            restored = Catalogue(Path(folder)).tasks[0]
            self.assertEqual(restored.remote, target)
            self.assertFalse(restored.is_home)
            self.assertEqual(Launch.from_task(restored).recreate().remote, target)
            self.assertIsNone(state.new_home().remote)

    def test_remote_history_never_falls_back_to_local_execution(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            ui = Mock()
            control = Control(Path(folder) / "broker", ui, lambda f: f())
            token = control.grant(Task("l", "Home", "", folder, ["kitty"]), controller=True)
            with self.assertRaisesRegex(ValueError, "remote launch"):
                control.prepare(dict(op="remember", remote=True, token=token["ATOWM_TOKEN"]))
            with self.assertRaisesRegex(ValueError, "workspace is local"):
                control.prepare(dict(op="refresh-apps", token=token["ATOWM_TOKEN"]))
            ui.catalogue.remember.assert_not_called()
            with self.assertRaises(ValueError):
                Launch("a", "Bad", "ssh://-invalid", folder, ["false"]).recreate()
            uri = "ssh://lab/work"
            task = Task("r", "Lab", uri, folder, terminal_command(uri))
            saved = Catalogue(Path(folder))
            saved.remember(Launch.from_task(task))
            saved.remember(Launch("old", "Lab", uri, folder, terminal_command(uri)))
            for entry in Catalogue(Path(folder)).history:
                self.assertEqual((entry.cwd, entry.command), ("/work", []))
                self.assertEqual(entry.recreate().command, terminal_command(uri))

    def test_only_local_controllers_can_save_an_ssh_frontend(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            ui = Mock(catalogue=Catalogue(Path(root)))
            control = Control(Path(root) / "broker", ui, lambda f: f())
            task = Task.for_remote("r", "ssh://lab/work")
            token = control.grant(task, controller=True)["ATOWM_TOKEN"]
            argv = ["kitty", "--", "example", "resume", "1"]
            control.prepare(dict(op="remember", token=token, command=argv, cwd=root))
            entry = Catalogue(Path(root)).history[0]
            self.assertEqual(entry.recreate().command, argv)
            self.assertEqual(entry.recreate().remote, task.remote)
            self.assertEqual(entry.recreate().cwd, root)
            control.prepare(dict(op="remember", token=token, command=argv, remote=True))
            entry = Catalogue(Path(root)).history[0]
            self.assertEqual(entry.recreate().command, terminal_command(task.project, command=argv))
            legacy = entry.persisted()
            del legacy["local_command"]
            self.assertEqual(Launch.restored(legacy).recreate().command, entry.recreate().command)
            control.prepare(dict(op="remember", token=token))
            self.assertEqual(Catalogue(Path(root)).history[0].recreate().command, task.command)

    def test_on_remote_uses_workspace_ssh_and_preserves_argv(self) -> None:
        target = Target.parse("ssh://me@[::1]:2222/space%20here")
        args = ["vim", "--", "two words", "'$HOME", ""]
        with (
            patch.dict(os.environ, target.environment()),
            patch.object(sys, "argv", ["on-remote", "--cwd", "/sub dir", "--", *args]),
            patch("os.execvp") as launch,
        ):
            on_remote()
            launch.assert_called_once_with("kitty", terminal_command(target.uri, "/sub dir", args))
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(sys, "argv", ["on-remote", "--", "false"]),
            patch("os.execvp") as launch,
            patch("sys.stderr"),
            self.assertRaises(SystemExit),
        ):
            on_remote()
        launch.assert_not_called()

    def test_remote_reports_share_one_local_lock_without_exporting_full_control(self) -> None:
        ui = Mock()
        ui.change.side_effect = Task.update
        task = Task("t", "One", "ssh://lab", "/", [])
        with tempfile.TemporaryDirectory() as root:
            control = Control(Path(root) / "broker", ui, lambda f: f())
            control.start()
            self.addCleanup(control.close)
            first = control.grant(task, controller=True)["ATOWM_TOKEN"]
            grant = control.grant(task)
            with patch.dict(os.environ, grant, XDG_RUNTIME_DIR=root), reports() as path:

                def send(op: str, **fields: object) -> dict[str, object]:
                    # Even a supplied token cannot select a different controller.
                    with socket.socket(socket.AF_UNIX) as client:
                        client.settimeout(3)
                        client.connect(path)
                        client.sendall(json.dumps(dict(token=first, op=op, **fields)).encode() + b"\n")
                        with client.makefile("rb") as stream:
                            return json.loads(stream.readline())

                self.assertIn("error", send("lock"))
                self.assertIn("error", send("title", value="hijack"))
                self.assertIn("error", send("remember", command=["false"]))
                self.assertIn("error", send("refresh-apps"))
                ui.ssh.applications.assert_not_called()
                control.ended(task, first)
                self.assertEqual(send("lock"), {"result": None})
                self.assertEqual(control.owners[task.id], grant["ATOWM_TOKEN"])
                menu = ui.ssh.applications.return_value
                self.assertEqual(send("refresh-apps", project="ssh://another"), {"result": None})
                ui.ssh.applications.assert_called_once_with(task.remote)
                menu.refresh.assert_called_once_with(ui.notifications.error)
                ui.ssh.applications.return_value = None
                self.assertEqual(send("refresh-apps"), {"error": "SSH is not connected"})
                argv = ["remote-only", "resume", "--", "id; $PATH", ""]
                self.assertIn("error", send("remember", cwd="relative", command=argv))
                self.assertIn("error", send("remember", command=[""]))
                self.assertIn(
                    "result",
                    send(
                        "remember",
                        cwd="/srv/sub",
                        command=argv,
                        project="ssh://another",
                        remote=False,
                        local_command=True,
                    ),
                )
                entry = ui.catalogue.remember.call_args.args[0]
                self.assertEqual(
                    (entry.project, entry.cwd, entry.command), ("ssh://lab", "/srv/sub", argv)
                )
                resumed = entry.recreate()
                self.assertEqual(resumed.cwd, str(Path.home()))
                self.assertEqual(
                    resumed.command,
                    [
                        "kitty",
                        "-o",
                        "close_on_child_death=yes",
                        "atowm-ssh",
                        "--cwd",
                        "/srv/sub",
                        "ssh://lab",
                        "--",
                        *argv,
                    ],
                )
                for op in ("close", "tab", "capture", "windows", "key", "status"):
                    self.assertIn("error", send(op))
                ui.close_workspace.assert_not_called()
                ui.window_request.assert_not_called()
                for op, value in (("title", "Index café"), ("working", ""), ("attention", "Review")):
                    self.assertIn("result", send(op, value=value))
                self.assertEqual(
                    (task.title, task.working, task.attention), ("Index café", True, "Review")
                )
                self.assertIn("result", send("ack"))
                self.assertIn("result", send("unlock"))
                self.assertFalse(task.working or task.attention)
                control.ended(task, grant["ATOWM_TOKEN"])
                self.assertIn("error", send("lock"))
            self.assertFalse(Path(path).exists())
