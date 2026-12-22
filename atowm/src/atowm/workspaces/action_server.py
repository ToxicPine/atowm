"""Take Action skill discovery, thread staging and plain Codex resume."""

import re
from pathlib import Path
from typing import Any

from atowm_common import DEFAULT_TERMINAL

from atowm.codex import requests
from atowm.codex.client import Server, run


def resume_command(session: str) -> list[str]:
    return [DEFAULT_TERMINAL, "--", "codex", "resume", session]


async def skills(server: Server, cwd: Path) -> dict[str, Any]:
    result = await server.call(requests.skills_list(cwds=[str(cwd)]))
    return {s["name"]: s for group in result["data"] for s in group["skills"] if s["enabled"]}


def skill_hints(cwd: Path) -> dict[str, str]:
    available = run(cwd, lambda server: skills(server, cwd))
    return {k: s.get("shortDescription") or s["description"] for k, s in available.items()}


def stage(cwd: Path, text: str) -> tuple[str, list[dict[str, str]]]:
    async def submit(server: Server) -> tuple[str, list[dict[str, str]]]:
        names = set(re.findall(r"(?<!\S)\$([\w.-]+)", text))
        available = await skills(server, cwd) if names else {}
        selected = [
            dict(type="skill", name=name, path=available[name]["path"])
            for name in sorted(names & available.keys())
        ]
        result = await server.call(requests.thread_start(cwd=str(cwd)))
        thread = result["thread"]["id"]
        # queue/add immediately dispatches a turn on an idle thread.
        await server.call(
            requests.thread_inject_items(
                threadId=thread,
                items=[dict(type="message", role="user", content=[dict(type="input_text", text=text)])],
            )
        )
        await server.call(requests.thread_name_set(threadId=thread, name=" ".join(text.split())[:72]))
        return thread, selected

    return run(cwd, submit)
