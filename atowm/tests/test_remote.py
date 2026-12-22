import json
import os
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from atowm.model import Catalogue, Launch, Task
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
            token = control.grant(Task("l", "Home", "", folder, ["kitty"]))["ATOWM_TOKEN"]
            control.prepare(dict(op="lock", token=token))
            with self.assertRaisesRegex(ValueError, "remote launch"):
                control.prepare(dict(op="remember", remote=True, token=token))
            with self.assertRaisesRegex(ValueError, "workspace is local"):
                control.prepare(dict(op="refresh-apps", token=token))
            ui.catalogue.remember.assert_not_called()
            with self.assertRaises(ValueError):
                Launch("a", "Bad", "ssh://-invalid", folder, ["false"]).recreate()

    def test_only_local_controllers_can_save_an_ssh_frontend(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            ui = Mock(catalogue=Catalogue(Path(root)))
            control = Control(Path(root) / "broker", ui, lambda f: f())
            task = Task.for_remote("r", "ssh://lab/work")
            token = control.grant(task)["ATOWM_TOKEN"]
            control.prepare(dict(op="lock", token=token))
            argv = ["kitty", "--", "example", "resume", "1"]
            control.prepare(dict(op="remember", token=token, command=argv, cwd=root))
            resumed = Catalogue(Path(root)).history[0].recreate()
            self.assertEqual((resumed.command, resumed.remote, resumed.cwd), (argv, task.remote, root))
            control.prepare(dict(op="remember", token=token, command=argv, remote=True))
            resumed = Catalogue(Path(root)).history[0].recreate()
            self.assertEqual(resumed.command, ["on-remote", "--", *argv])
            control.prepare(dict(op="remember", token=token))
            self.assertEqual(Catalogue(Path(root)).history[0].recreate().command, task.command)

    def test_remote_reports_share_one_local_lock_without_exporting_full_control(self) -> None:
        ui = Mock()
        ui.change.side_effect = Task.update
        task = Task("t", "One", "ssh://lab", "/", [])
        with tempfile.TemporaryDirectory() as root:
            control = Control(Path(root) / "broker", ui, lambda f: f())
            control.start()
            self.addCleanup(control.close)
            first = control.grant(task)["ATOWM_TOKEN"]
            control.prepare(dict(op="lock", token=first))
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

                self.assertIn("error", send("share", state="working"))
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
                    ),
                )
                resumed = ui.catalogue.remember.call_args.args[0].recreate()
                self.assertEqual((resumed.project, resumed.cwd), ("ssh://lab", str(Path.home())))
                self.assertEqual(resumed.command, ["on-remote", "--cwd", "/srv/sub", "--", *argv])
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
                local = control.grant(task)["ATOWM_TOKEN"]
                control.prepare(dict(op="share", token=local, state="working"))
                self.assertEqual(send("share", state="working", value="Approve?"), {"result": "member"})
                self.assertIn("error", send("title", value="hijack"))
                self.assertIn("error", send("share", state="close"))
                self.assertEqual(task.attention, "Approve?")
                timer = task.run
            # Re-create the SSH listener with the same terminal grant. An offline
            # completion supersedes the last approval without stopping its peer.
            with patch.dict(os.environ, grant, XDG_RUNTIME_DIR=root), reports() as path:
                self.assertEqual(send("share", state="complete"), {"result": "member"})
                self.assertEqual(task.attention, "")
                self.assertIs(task.run, timer)
                control.prepare(dict(op="share", token=local, state="complete"))
                self.assertEqual(task.outcome, "complete")
                control.ended(task, grant["ATOWM_TOKEN"])
                self.assertIn("error", send("lock"))
            self.assertFalse(Path(path).exists())
