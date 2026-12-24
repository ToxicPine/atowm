"""Codex chats that hold a request until its terminal starts it."""

import re
from dataclasses import dataclass
from pathlib import Path

from atowm_action import requests
from atowm_action.codex import Server, run

# Plugin names can include a namespace. Sentence punctuation isn't part of a skill.
SKILL = re.compile(r"(?<![\w$])\$([\w-]+(?:[.:][\w-]+)*)")


@dataclass(frozen=True)
class Skill:
    description: str
    path: Path


async def available(server: Server, cwd: Path) -> dict[str, Skill]:
    result = await server.call(requests.skills_list(cwds=[str(cwd)]))
    return {
        s["name"]: Skill(
            " ".join((s.get("shortDescription") or s["description"]).split()), Path(s["path"])
        )
        for group in result["data"]
        for s in group["skills"]
        if s["enabled"]
    }


def skills(cwd: Path) -> dict[str, Skill]:
    return run(cwd, lambda server: available(server, cwd))


def archive(cwd: Path, session: str) -> None:
    run(cwd, lambda server: server.call(requests.thread_archive(threadId=session)))


def stage(cwd: Path, text: str, picked: dict[str, Path]) -> tuple[str, list[dict[str, str]]]:
    thread: str | None = None

    async def submit(server: Server) -> tuple[str, list[dict[str, str]]]:
        nonlocal thread
        await server.require_access()
        names = set(SKILL.findall(text))
        found = await available(server, cwd) if names else {}
        for name, path in picked.items():
            if name not in found or found[name].path != path:
                raise ValueError(f"Select ${name} again for this checkout.")
        selected = [
            dict(type="skill", name=name, path=str(found[name].path))
            for name in sorted(names & found.keys())
        ]
        # The server already runs in cwd. Passing cwd again can persist trust.
        # A sandbox override would also persist into the interactive session.
        result = await server.call(requests.thread_start())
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

    try:
        return run(cwd, submit)
    except Exception as error:
        # The staging connection may have died after saving the thread.
        # Its server has exited, so archive via a fresh connection.
        if thread:
            try:
                archive(cwd, thread)
            except (OSError, ValueError) as cleanup:
                raise ValueError(
                    f"{error} Could not archive unstarted Codex chat {thread}. {cleanup}"
                ) from error
        raise
