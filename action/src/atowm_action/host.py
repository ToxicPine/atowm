"""One JSON exchange on an SSH host. No display or desktop session needed."""

import json
import sqlite3
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any
from uuid import UUID

from atowm_remote import receipts

from atowm_action.chats import archive, skills
from atowm_action.codex import Server, SignedOut, run
from atowm_action.environment import HOME
from atowm_action.plan import DraftError, Location, Plan, current_location, resolve
from atowm_action.projects import RemoteBranch, Worktree, WorktreeBase
from atowm_action.schema import check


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


def prepare(message: dict[str, Any]) -> receipts.Reply:
    raw = message["plan"]
    plan = Plan(absolute(raw["folder"]), raw["detail"], decode_base(raw["base"]), raw["prompt"])
    if plan.base and message["tree"]:
        plan.tree = decode_tree(message["tree"])
    try:
        cwd, session, found = plan.stage({k: Path(v) for k, v in message["picked"].items()})
        reply: receipts.Reply = dict(status="ok", session=session, cwd=str(cwd), skills=found)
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
    if op == "abandon":
        # A lost reply may have left an unstarted chat. Never create one to clean it up.
        saved = receipts.lookup("take-action", "prepare", message["key"])
        if saved["status"] == "ok":
            archive(absolute(str(saved["cwd"])), str(UUID(str(saved["session"]))))
        return dict(status="ok")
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
        case "archive":
            archive(path, str(UUID(message["session"])))
            return dict(status="ok")
        case _:
            raise ValueError("Unknown Take Action operation")


if __name__ == "__main__":
    try:
        reply = respond(json.load(sys.stdin))
    except DraftError as error:
        reply = dict(status="draft", error=str(error))
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        reply = dict(status="error", error=failure(error))
    print(json.dumps(reply, default=str))
