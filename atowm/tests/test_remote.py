import tempfile
import unittest
from pathlib import Path

from atowm.model import Catalogue, Launch, Task
from atowm_viewer import Target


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
