"""Exercise the actual command hooks and session boundary in the built plugins."""

import asyncio
import json
import os
import shlex
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from atowm_harness.activity import Activity, Reporter
from atowm_harness.plugins import PluginSession
from atowm_harness.reports import ANTIGRAVITY, CLAUDE


async def check(path: str) -> None:
    async def hook(command: str, **data: object) -> None:
        proc = await asyncio.create_subprocess_exec(
            *shlex.split(command),
            env=os.environ | {"ATOWM_AGENT_HOOK": path},
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )
        stdout, _ = await proc.communicate(json.dumps(data).encode())
        assert proc.returncode == 0 and not stdout

    claude = json.loads(Path(sys.argv[1]).read_text())["hooks"]
    agy = json.loads(Path(sys.argv[2]).read_text())["atowm"]
    session = str(uuid4())
    reporter = Reporter()

    async def prompt(event: str, **fields: object) -> None:
        command = claude[event][0]["hooks"][0]["command"]
        await hook(command, session_id=session, hook_event_name=event, **fields)

    async def invocation(event: str, **fields: object) -> None:
        command = agy[event][0]["command"]
        await hook(command, conversationId=session, hookEventName=event, **fields)

    window = PluginSession(CLAUDE, reporter, None)
    async with await asyncio.start_unix_server(window.receive, path):
        await prompt("UserPromptSubmit", prompt="First\nrequest")
        await prompt("PermissionRequest")
        await prompt("PostToolBatch", agent_id="child")
        assert reporter.activity.attention
        await prompt("PostToolBatch")
        assert reporter.activity == Activity("working")
        await prompt("Interrupt")
        await prompt("Stop")
        assert reporter.activity == Activity("stopped")
        await prompt("UserPromptSubmit", prompt="Next")
        await prompt("StopFailure")
        assert reporter.activity == Activity("failed") and reporter.title == "First request"
        assert reporter.command == ["kitty", "--", "atowm-claude", "--resume", session]

    window = PluginSession(ANTIGRAVITY, reporter, None)
    async with await asyncio.start_unix_server(window.receive, path):
        await invocation("PreInvocation", lastUserInput="Review")
        await invocation("Stop", rootConversationId=str(uuid4()), terminationReason="ERROR")
        await invocation("Stop", fullyIdle=False)
        assert reporter.activity == Activity("working")
        await invocation("Stop", terminationReason="USER_CANCELED")
        assert reporter.activity == Activity("stopped")
        await invocation("PreInvocation")
        await invocation("Stop", terminationReason="ERROR")
        assert reporter.activity == Activity("failed")
        await invocation("PreInvocation")
        await invocation("Stop", fullyIdle=True, terminationReason="NO_TOOL_CALL")
        assert reporter.activity == Activity("complete") and reporter.title == "Review"
        assert reporter.command == ["kitty", "--", "atowm-antigravity", "--conversation", session]

        with patch.dict(os.environ, ATOWM_TOKEN="remote"):
            await invocation("PreInvocation")
            assert reporter.command == ["atowm-antigravity", "--conversation", session]


with tempfile.TemporaryDirectory(dir="/tmp") as folder:
    asyncio.run(check(folder + "/hook"))
