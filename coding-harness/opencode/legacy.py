"""Launcher and local helper for the standalone OpenCode 1.19 plugin."""

import asyncio
import os
import sys

from atowm_harness.reports import OPENCODE, local_reports, remote
from atowm_viewer import Target

if sys.argv[1:] == ["--report"]:
    asyncio.run(local_reports())
elif target := Target.from_environment():
    remote(OPENCODE, target, ("env", "ATOWM_OPENCODE=1", "opencode", *sys.argv[1:]))
else:
    os.execvp("opencode", ["opencode", *sys.argv[1:]])
