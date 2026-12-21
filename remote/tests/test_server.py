import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from atowm_remote.server import application, caption, catalogue, handle

SESSION = "a" * 32


class Server(unittest.TestCase):
    def test_caption(self) -> None:
        self.assertEqual(caption([], "Editor"), "Editor")
        self.assertEqual(caption([{"focused": True, "name": "  a\nb  "}], "Editor"), "a b")
        title = caption([{"focused": True, "name": "é" * 150}], "Editor")
        self.assertEqual(title, "é" * 127)

    def test_login_shell_starts_in_the_decoded_directory(self) -> None:
        with tempfile.TemporaryDirectory(prefix="project space ") as folder:
            path = Path(folder).resolve()
            shell = path / "shell"
            shell.write_text(
                f"#!{sys.executable}\nimport os, sys\nprint(sys.argv[1], os.getcwd(), os.environ['PWD'])\n"
            )
            shell.chmod(0o700)
            result = subprocess.check_output(
                [sys.executable, "-I", "-m", "atowm_remote", "--shell-path", str(path).encode().hex()],
                env={**os.environ, "SHELL": str(shell)},
                text=True,
            )
            self.assertEqual(result.strip(), f"-l {path} {path}")

    def test_reconnect_is_scoped_to_project_and_close_targets_one_leaf(self) -> None:
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, XDG_RUNTIME_DIR=folder):
            runtime = Path(folder)
            directory = runtime / f"atowm-vnc-{SESSION}"
            with self.assertRaises(ValueError):
                handle(dict(op="close", session="../other"))
            self.assertEqual(handle(dict(op="attach", session=SESSION)), dict(status="gone"))
            directory.mkdir()
            (directory / "app.json").write_text(json.dumps(dict(path="/x", desktop="a", name="A")))
            for i, invalid in enumerate(("bad json", "null", "{}", '{"path":"/x","name":false}')):
                other = runtime / f"atowm-vnc-{i:032x}"
                other.mkdir()
                (other / "app.json").write_text(invalid)
            with patch("atowm_remote.server.installed", return_value=[]) as installed:
                self.assertFalse(catalogue(runtime, "/elsewhere"))
                self.assertEqual(catalogue(runtime, "/x")[0]["session"], SESSION)
                with self.assertRaises(ValueError):
                    application("a")
                installed.assert_called_with(False)
            tree = dict(nodes=[dict(pid=42, id=2), dict(pid=43, id=3, focused=True)])
            with (
                patch("atowm_common.sway.query", return_value=tree),
                patch("atowm_common.sway.command") as command,
            ):
                handle(dict(op="close", session=SESSION))
                command.assert_called_once_with("[con_id=3] kill")
