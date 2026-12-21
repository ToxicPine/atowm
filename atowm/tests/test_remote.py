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

                def send(op: str, **fields: str) -> dict[str, object]:
                    # Even a supplied token cannot select a different controller.
                    with socket.socket(socket.AF_UNIX) as client:
                        client.settimeout(3)
                        client.connect(path)
                        client.sendall(json.dumps(dict(token=first, op=op, **fields)).encode() + b"\n")
                        with client.makefile("rb") as stream:
                            return json.loads(stream.readline())

                self.assertIn("error", send("lock"))
                self.assertIn("error", send("title", value="hijack"))
                control.ended(task, first)
                self.assertEqual(send("lock"), {"result": None})
                self.assertEqual(control.owners[task.id], grant["ATOWM_TOKEN"])
                for op in ("close", "tab", "remember", "capture", "windows", "key", "status"):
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
