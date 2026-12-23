"""One JSON exchange on the selected SSH host. No display or desktop session needed."""

import json
import sqlite3
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any
from uuid import UUID

from atowm_remote import receipts

from atowm.codex.client import Server, SignedOut, run
from atowm.environment import HOME
from atowm.workspaces.action import DraftError, Location, Plan, Preparation, current_location, resolve
from atowm.workspaces.action_remote import absolute, decode_base, decode_tree
from atowm.workspaces.action_server import ActionOptions, archive, skill_hints


def failure(error: Exception) -> str:
    if isinstance(error, SignedOut):
        return "Sign in on the remote host with atowm-action-codex login."
    return str(error)


def prepare(message: dict[str, Any]) -> receipts.Reply:
    raw = message["plan"]
    plan = Plan(absolute(raw["folder"]), raw["detail"], decode_base(raw["base"]), raw["prompt"], "")
    preparation = Preparation(ActionOptions())
    if plan.base and message["tree"]:
        preparation.created[plan.folder, plan.base] = decode_tree(message["tree"])
    try:
        cwd, session, skills = preparation.stage(
            plan, {k: Path(v) for k, v in message["picked"].items()}
        )
        reply: receipts.Reply = dict(status="ok", session=session, cwd=str(cwd), skills=skills)
    except (OSError, ValueError) as error:
        reply = dict(status="error", error=failure(error))
    tree = preparation.saved(plan)
    reply["tree"] = {k: str(v) for k, v in asdict(tree).items()} if tree else None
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
            archive(absolute(str(saved["cwd"])), str(UUID(str(saved["session"]))), ActionOptions())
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
            skills = skill_hints(path, ActionOptions())
            return dict(status="ok", skills={name: asdict(skill) for name, skill in skills.items()})
        case "archive":
            archive(path, str(UUID(message["session"])), ActionOptions())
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
