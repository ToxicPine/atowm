import json
import subprocess
import sys
import unittest

LOG = """
import logging
from atowm_common.diagnostics import log_json
log_json()
logging.warning("Cannot read %s: %s", "worktree", 'a "quoted"\\nerror')
try:
    raise OSError("Disk full")
except OSError:
    logging.exception("Could not save")
"""


class Diagnostics(unittest.TestCase):
    def test_each_message_is_one_json_line(self) -> None:
        result = subprocess.run([sys.executable, "-I", "-c", LOG], capture_output=True, check=True)
        self.assertEqual(result.stdout, b"")
        warning, error = map(json.loads, result.stderr.splitlines())
        self.assertEqual(warning, {"warning": 'Cannot read worktree: a "quoted"\nerror'})
        self.assertEqual(error["error"], "Could not save")
        self.assertTrue(error["traceback"].endswith("OSError: Disk full"))
