"""The Codex chat of one Take Action dialog.

The request waits in the chat's queue. Codex starts it as soon as a terminal
opens the chat. Until then the dialog can take it back and queue another one.
"""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from atowm_action import requests
from atowm_action.codex import Server, run
from atowm_action.environment import HOME

# Plugin names can include a namespace. Sentence punctuation isn't part of a skill.
SKILL = re.compile(r"(?<![\w$])\$([\w-]+(?:[.:][\w-]+)*)")


# The name of a chat until it has a request.
TITLE = "Take Action"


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


class Taken(ValueError):
    """Something else wrote to the chat, so it is not ours to change any more."""

    def __init__(self) -> None:
        super().__init__("Another app is using this chat.")


async def queued(server: Server, thread: str) -> list[dict[str, Any]]:
    return (await server.call(requests.thread_queue_list(threadId=thread)))["data"]


async def contents(server: Server, thread: str, key: str) -> tuple[list[str], str | None]:
    """Our waiting requests, and our turn if it ended without an answer."""
    waiting = await queued(server, thread)
    turns = (await server.call(requests.thread_turns_list(threadId=thread, itemsView="full")))["data"]
    items = [item for turn in turns for item in turn["items"]]
    if (
        any(request["clientUserMessageId"] != key for request in waiting)
        or any(item["type"] != "userMessage" or item.get("clientId") != key for item in items)
        or not len(turns) == len(items) <= 1
    ):
        raise Taken()
    return [request["id"] for request in waiting], turns[0]["id"] if turns else None


async def take_back(server: Server, thread: str, key: str) -> None:
    """Empty the chat, provided that it holds nothing but our unanswered request."""
    waiting, turn = await contents(server, thread, key)
    for request in waiting:
        removed = await server.call(
            requests.thread_queue_delete(threadId=thread, queuedSubmissionId=request)
        )
        if not removed["deleted"]:
            raise Taken()
    if turn:
        try:
            # Only one server at a time can open a chat for writing.
            await server.call(requests.thread_resume(threadId=thread, excludeTurns=True))
        except ValueError as error:
            if "active writer" in str(error):
                raise Taken() from error
            raise
        await server.call(requests.thread_revert(threadId=thread, beforeTurnId=turn))


def create(cwd: Path) -> str:
    async def start(server: Server) -> str:
        await server.require_access()
        # The server already runs in cwd. Passing cwd again can persist trust.
        # A sandbox override would also persist into the interactive session.
        # Only paginated chats can be reverted.
        result = await server.call(requests.thread_start(historyMode="paginated"))
        thread = result["thread"]["id"]
        # Codex saves a chat once it has a name or a turn.
        await server.call(requests.thread_name_set(threadId=thread, name=TITLE))
        return thread

    return run(cwd, start)


def submit(cwd: Path, thread: str, key: str, text: str, picked: dict[str, Path]) -> None:
    """Leave the request in the chat, in place of an earlier one without an answer."""

    async def prepare(server: Server) -> list[dict[str, object]]:
        await server.require_access()
        names = set(SKILL.findall(text))
        found = await available(server, cwd) if names else {}
        for name, path in picked.items():
            if name not in found or found[name].path != path:
                raise ValueError(f"Select ${name} again for this checkout.")
        await take_back(server, thread, key)
        return [
            dict(type="skill", name=name, path=str(found[name].path))
            for name in sorted(names & found.keys())
        ]

    async def queue(server: Server) -> None:
        await server.call(requests.thread_name_set(threadId=thread, name=" ".join(text.split())[:72]))
        message = [dict(type="text", text=text), *skills]
        added = await server.call(
            requests.thread_queue_add(threadId=thread, clientUserMessageId=key, input=message)
        )
        ident = added["queuedSubmission"]["id"]
        if [request["id"] for request in await queued(server, thread)] != [ident]:
            await server.call(requests.thread_queue_delete(threadId=thread, queuedSubmissionId=ident))
            raise ValueError("An earlier attempt was still running. Try again.")

    skills = run(cwd, prepare)
    # A server that has opened the chat would start the request at once.
    run(cwd, queue)


def withdraw(thread: str, key: str) -> None:
    """Delete the chat unless something has happened in it."""

    async def delete(server: Server) -> None:
        waiting, turn = await contents(server, thread, key)
        if turn is None and len(waiting) <= 1:
            await server.call(requests.thread_delete(threadId=thread))

    run(HOME, delete)


def location(thread: str) -> Path:
    """The file that changes as soon as something happens in the chat."""

    async def read(server: Server) -> Path:
        return Path((await server.call(requests.thread_read(threadId=thread)))["thread"]["path"])

    return run(HOME, read)


def untouched(thread: str, key: str) -> None:
    """Fail if something else opened the chat or wrote to it."""

    async def look(server: Server) -> None:
        _, turn = await contents(server, thread, key)
        if turn:
            raise Taken()

    run(HOME, look)
