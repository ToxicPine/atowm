"""One JSON exchange on an SSH host. No display or desktop session needed."""

import json
import sqlite3
import sys
import time
from dataclasses import asdict
from functools import partial
from pathlib import Path
from typing import Any
from uuid import UUID

from atowm_remote import receipts

from atowm_action.chats import Taken, create, location, skills, untouched, withdraw
from atowm_action.codex import Server, SignedOut, run
from atowm_action.environment import HOME
from atowm_action.plan import DraftError, Location, Plan, current_location, resolve
from atowm_action.projects import RemoteBranch, Worktree, WorktreeBase
from atowm_action.schema import check

WATCH = 5 * 60


def absolute(value: str) -> Path:
    if not Path(value).is_absolute() or not value.isprintable():
        raise ValueError("Invalid directory")
    return Path(value)


def decode_base(value: str | dict[str, str] | None) -> WorktreeBase | None:
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, dict):
        check(value, dict(remote=str, branch=str), "Git remote")
        return RemoteBranch(value["remote"], value["branch"])
    raise ValueError("Invalid checkout base")


def decode_tree(item: dict[str, str]) -> Worktree:
    check(item, dict(task_id=str, path=str, source_root=str, subdir=str), "Saved checkout")
    relative = Path(item["subdir"])
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("Invalid checkout subdirectory")
    return Worktree(item["task_id"], absolute(item["path"]), absolute(item["source_root"]), relative)


def failure(error: Exception) -> str:
    if isinstance(error, SignedOut):
        return "Sign in on the remote host with atowm-action-codex login."
    return str(error)


def saved_chat(key: str) -> str | None:
    """The chat of a dialog, even if the reply that named it got lost."""
    saved = receipts.lookup("take-action", "chat", key)
    return str(UUID(str(saved["session"]))) if saved["status"] == "ok" else None


def open_chat(key: str, cwd: Path) -> str:
    if session := saved_chat(key):
        return session
    reply = dict(status="ok", session=create(cwd))
    # A chat without a request is not in any list, so it doesn't matter if this one gets lost.
    saved = receipts.once(dict(session="take-action", op="chat", key=key), lambda: dict(reply))
    return str(UUID(str(saved["session"])))


def watch(key: str) -> receipts.Reply:
    """Reply once something else has written to the chat, or after a while so that nothing stays behind."""
    if session := saved_chat(key):

        def state() -> tuple[int, int] | None:
            try:
                now = path.stat()
            except FileNotFoundError:
                return None
            return now.st_mtime_ns, now.st_size

        path = location(session)
        before = state()
        untouched(session, key)
        end = time.monotonic() + WATCH
        while time.monotonic() < end:
            if (now := state()) != before:
                before = now
                untouched(session, key)
            time.sleep(1)
    return dict(status="ok")


def prepare(message: dict[str, Any]) -> receipts.Reply:
    raw = message["plan"]
    plan = Plan(absolute(raw["folder"]), raw["detail"], decode_base(raw["base"]), raw["prompt"])
    if plan.base and message["tree"]:
        plan.tree = decode_tree(message["tree"])
    try:
        picked = {k: Path(v) for k, v in message["picked"].items()}
        cwd, session = plan.stage(message["chat"], picked, partial(open_chat, message["chat"]))
        reply: receipts.Reply = dict(status="ok", session=session, cwd=str(cwd))
    except Taken as error:
        reply = dict(status="taken", error=str(error))
    except (OSError, ValueError) as error:
        reply = dict(status="error", error=failure(error))
    reply["tree"] = {k: str(v) for k, v in asdict(plan.tree).items()} if plan.tree else None
    return reply


def respond(message: dict[str, Any]) -> receipts.Reply:
    op = message["op"]
    if op == "prepare":
        # Reserve before Git or Codex can mutate anything. Only the fingerprint
        # and result are persisted, never the draft or the unaccepted suffix.
        identity = dict(
            session="take-action", op=op, key=message["key"], request=json.dumps(message, sort_keys=True)
        )
        try:
            return receipts.once(identity, lambda: prepare(message))
        except (OSError, sqlite3.Error, ValueError) as error:
            # A failed reservation or lookup says nothing about an earlier attempt.
            return dict(status="unavailable", error=str(error))
    if op == "withdraw":
        # A lost reply may have left an unstarted chat. Never create one to clean it up.
        if session := saved_chat(message["chat"]):
            withdraw(session, message["chat"])
        return dict(status="ok")
    if op == "watch":
        return watch(message["chat"])
    path = absolute(message["path"]) if message["path"] else HOME
    match op:
        case "home":
            folder, detail = current_location(path)
            run(folder, Server.require_access)
            return dict(status="ok", folder=str(folder), detail=detail)
        case "directory":
            return dict(status="ok", directory=path.is_dir())
        case "resolve":
            folder, detail, base = resolve(
                Location(**message["location"]), path, message["projects"], absolute(message["previous"])
            )
            return dict(
                status="ok",
                folder=str(folder),
                detail=detail,
                base=base if isinstance(base, str) or base is None else asdict(base),
            )
        case "skills":
            return dict(status="ok", skills={k: asdict(v) for k, v in skills(path).items()})
        case _:
            raise ValueError("Unknown Take Action operation")


if __name__ == "__main__":
    try:
        reply = respond(json.load(sys.stdin))
    except DraftError as error:
        reply = dict(status="draft", error=str(error))
    except Taken as error:
        reply = dict(status="taken", error=str(error))
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        reply = dict(status="error", error=failure(error))
    print(json.dumps(reply, default=str))
