import fcntl
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from atowm_remote import macos


class Displays(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.enterContext(patch.dict(os.environ, XDG_RUNTIME_DIR=folder.name))
        self.launchctl = self.enterContext(patch("atowm_remote.macos.subprocess.run"))

    def display(self, digit: str) -> Path:
        directory = self.root / f"atowm-vnc-{digit * 32}"
        directory.mkdir()
        return directory

    def test_only_leftovers_are_removed(self) -> None:
        starting, running, crashed = map(self.display, "abc")
        (crashed / "owner").touch()
        with (running / "owner").open("wb") as owner:
            fcntl.flock(owner, fcntl.LOCK_EX)
            macos.runtime()
        self.assertEqual(set(self.root.iterdir()), {starting, running})
        self.launchctl.assert_called_once()
        self.assertEqual(self.launchctl.call_args[0][0][1], "bootout")

    def test_failed_start_explains_itself_and_leaves_nothing(self) -> None:
        directory = self.root / f"atowm-vnc-{'d' * 32}"

        def launchctl(command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
            if command[1] == "bootstrap":
                (directory / "log").write_text('noise\n{"error": "Allow it first."}\nmore noise\n')
            return subprocess.CompletedProcess(command, 0, "", "")

        self.launchctl.side_effect = launchctl
        with self.assertRaisesRegex(ValueError, "Allow it first."):
            macos.start(directory, self.root, {})
        self.assertFalse(directory.exists())


if __name__ == "__main__":
    unittest.main()
