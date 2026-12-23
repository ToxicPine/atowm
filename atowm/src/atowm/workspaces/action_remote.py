"""Take Action over a non-interactive SSH channel. Drafts only cross it at Start."""

from __future__ import annotations

import json
import secrets
import time
from dataclasses import asdict, replace
from functools import partial
from pathlib import Path
from typing import Any
from uuid import UUID

from atowm_viewer import Target
from atowm_viewer.client import Disconnected, RequestError, exchange

from atowm.model import Task, remote_project
from atowm.projects import RemoteBranch, Worktree, WorktreeBase
from atowm.schema import check
from atowm.workspaces.action import DraftError, Location, Pending, Plan, Preparation, Staged
from atowm.workspaces.action_server import ActionOptions, Skill


def decode_base(value: str | dict[str, str] | None) -> WorktreeBase | None:
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, dict):
        check(value, dict(remote=str, branch=str), "Git remote")
        return RemoteBranch(value["remote"], value["branch"])
    raise ValueError("Invalid checkout base")


def absolute(value: str) -> Path:
    if not Path(value).is_absolute() or not value.isprintable():
        raise ValueError("Invalid remote directory")
    return Path(value)


def decode_tree(item: dict[str, str]) -> Worktree:
    check(item, dict(task_id=str, path=str, source_root=str, subdir=str), "Saved checkout")
    relative = Path(item["subdir"])
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("Invalid checkout subdirectory")
    return Worktree(item["task_id"], absolute(item["path"]), absolute(item["source_root"]), relative)


class RemotePreparation(Preparation):
    target: Target

    def __init__(self, target: Target, projects: list[str], control: str) -> None:
        super().__init__(ActionOptions(), Path(target.path or "~"))
        self.target = target
        self.control = control
        self.projects = [
            t.path
            for uri in projects
            if (t := remote_project(uri)) and t.endpoint == target.endpoint and t.path
        ]

    def call(self, op: str, *, timeout: int = 40, **data: object) -> dict[str, Any]:
        payload = json.dumps(dict(op=op, **data), default=str).encode()
        raw = exchange(
            self.target.ssh_args(control=self.control, command="atowm-action-host"),
            payload,
            timeout=timeout,
            missing=f"Install the atowm action-host package on {self.target.destination}.",
        )
        try:
            reply = json.loads(raw)
        except ValueError as error:
            raise OSError("Invalid Take Action response. Check the remote installation.") from error
        if not isinstance(reply, dict) or "status" not in reply:
            raise OSError("Incompatible remote Take Action helper.")
        if op == "resolve" and reply["status"] == "draft":
            raise DraftError(str(reply["error"]))
        if reply["status"] == "unavailable":
            raise OSError(str(reply.get("error", "Remote receipt unavailable.")))
        if reply["status"] == "error" and op != "prepare":
            raise ValueError(str(reply.get("error", "Remote operation failed.")))
        return reply

    def home(self) -> tuple[Path, str]:
        reply = self.call("home", path=self.target.path)
        check(reply, dict(status=str, folder=str, detail=str), "Remote folder")
        return absolute(reply["folder"]), reply["detail"]

    def is_dir(self, path: Path) -> bool:
        return self.call("directory", path=path).get("directory") is True

    def resolve(
        self, location: Location, current: Path, previous: Path
    ) -> tuple[Path, str, WorktreeBase | None]:
        reply = self.call(
            "resolve", path=current, projects=self.projects, previous=previous, location=asdict(location)
        )
        check(
            reply,
            dict(status=str, folder=str, detail=str, base=(str, dict, type(None))),
            "Remote checkout",
        )
        return absolute(reply["folder"]), reply["detail"], decode_base(reply["base"])

    def skills(self, path: Path) -> dict[str, Skill]:
        reply = self.call("skills", path=path)
        check(reply, dict(status=str, skills={str: dict(description=str, path=str)}), "Remote skills")
        return {
            name: Skill(s["description"], absolute(s["path"])) for name, s in reply["skills"].items()
        }

    def archive(self, task: Task, session: str) -> None:
        assert task.remote
        self.call("archive", path=task.remote.path, session=session)

    def deliver(self, pending: Pending) -> dict[str, Any]:
        # Only staging is deduplicated. Never replay the terminal command.
        send = partial(self.call, "prepare", key=pending.key, **pending.request)
        timeout = 150
        deadline = time.monotonic() + timeout
        try:
            return send(timeout=timeout)
        except Disconnected:
            remaining = int(deadline - time.monotonic())
            if remaining <= 0:
                raise
            return send(timeout=remaining)

    def stage(self, plan: Plan, picked: dict[str, Path] | None) -> Staged:
        tree = self.saved(plan)
        request: dict[str, object] = dict(
            plan=asdict(replace(plan, suffix="")),
            picked=dict(picked or {}),
            tree=asdict(tree) if tree else None,
        )
        if self.pending is None or self.pending.request != request:
            key = secrets.token_hex(16)
            self.pending = Pending(key, request, partial(self.call, "abandon", key=key))
        try:
            reply = self.deliver(self.pending)
        except (OSError, RequestError) as error:
            raise ValueError(f"{str(error).rstrip('.')}. Press Start to retry.") from error
        if reply["status"] == "pending":
            raise ValueError("The host is still preparing the request. Press Start again later.")
        if reply["status"] not in ("ok", "error"):
            raise ValueError("Remote result unconfirmed. Press Start to retry.")
        if reply["status"] == "error":
            if plan.base and reply.get("tree"):
                self.created[plan.folder, plan.base] = decode_tree(reply["tree"])
            self.pending = None
            raise ValueError(str(reply.get("error", "Remote preparation failed.")))
        check(
            reply,
            dict(
                status=str,
                cwd=str,
                session=str,
                tree=(dict, type(None)),
                skills=[dict(type=str, name=str, path=str)],
            ),
            "Remote launch",
        )
        session = str(UUID(reply["session"]))
        cwd = absolute(reply["cwd"])
        if plan.base and reply["tree"]:
            self.created[plan.folder, plan.base] = decode_tree(reply["tree"])
        self.pending = None
        return cwd, session, reply["skills"]
