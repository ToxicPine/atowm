"""Take Action over a non-interactive SSH channel. Drafts only cross it at Start."""

from __future__ import annotations

import json
import secrets
import subprocess
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any
from uuid import UUID

from atowm_viewer import Target, ssh_environment

from atowm.autocomplete import Autocomplete
from atowm.environment import HOME
from atowm.model import Task, remote_project, terminal_command, uid
from atowm.projects import RemoteBranch, Worktree, WorktreeBase
from atowm.schema import check
from atowm.workspaces.action import DraftError, Plan, Preparation, Prepared, parse, recommend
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
    def __init__(self, target: Target, projects: list[str], control: str) -> None:
        super().__init__(ActionOptions())
        self.target = target
        self.control = control
        self.projects = [
            t.path
            for uri in projects
            if (t := remote_project(uri)) and t.endpoint == target.endpoint and t.path
        ]
        self.pending: str | None = None

    def call(self, op: str, **data: object) -> dict[str, Any]:
        args = self.target.ssh_args(control=self.control, command="atowm-action-host")
        message = json.dumps(dict(op=op, **data), default=str)
        try:
            result = subprocess.run(
                args,
                input=message.encode(),
                capture_output=True,
                env=ssh_environment(),
                timeout=150 if op == "prepare" else 40,
            )
        except subprocess.TimeoutExpired as error:
            raise TimeoutError(f"{self.target.destination} did not respond.") from error
        if result.returncode in (126, 127):
            raise DraftError(f"Install the atowm action-host package on {self.target.destination}.")
        if result.returncode:
            detail = result.stderr.decode(errors="replace").strip()[:512]
            raise OSError(detail or f"Could not connect to {self.target.destination}.")
        try:
            reply = json.loads(result.stdout)
        except ValueError as error:
            raise OSError("Invalid Take Action response. Check the remote installation.") from error
        if not isinstance(reply, dict) or "status" not in reply:
            raise OSError("Incompatible remote Take Action helper.")
        if op == "resolve" and reply["status"] == "draft":
            raise DraftError(str(reply["error"]))
        if reply["status"] == "unavailable":
            raise OSError(str(reply.get("error", "Remote receipt unavailable.")))
        if reply["status"] == "error" and op not in ("prepare", "receipt"):
            raise ValueError(str(reply.get("error", "Remote operation failed.")))
        return reply

    def home(self) -> tuple[Path, str]:
        reply = self.call("home", path=self.target.path)
        check(reply, dict(status=str, folder=str, detail=str), "Remote folder")
        return absolute(reply["folder"]), reply["detail"]

    def infer(self, text: str, current: Path, autocomplete: Autocomplete, previous: Path) -> Plan:
        def is_dir(path: Path) -> bool:
            return self.call("directory", path=path).get("directory") is True

        commands, prompt = parse(text, is_dir=is_dir)
        location, suffix = recommend(text, commands, current, autocomplete, local=HOME)
        reply = self.call(
            "resolve", path=current, projects=self.projects, previous=previous, location=asdict(location)
        )
        check(
            reply,
            dict(status=str, folder=str, detail=str, base=(str, dict, type(None))),
            "Remote checkout",
        )
        return Plan(
            absolute(reply["folder"]), reply["detail"], decode_base(reply["base"]), prompt, suffix
        )

    def skills(self, path: Path) -> dict[str, Skill]:
        reply = self.call("skills", path=path)
        check(reply, dict(status=str, skills={str: dict(description=str, path=str)}), "Remote skills")
        return {
            name: Skill(s["description"], absolute(s["path"])) for name, s in reply["skills"].items()
        }

    def archive(self, task: Task, session: str) -> None:
        assert task.remote
        self.call("archive", path=task.remote.path, session=session)

    def prepare(self, plan: Plan, picked: dict[str, Path] | None = None) -> Prepared:
        # Never resubmit the mutation after a timeout, even on another SSH connection.
        checking = self.pending is not None
        try:
            if self.pending:
                reply = self.call("receipt", key=self.pending)
            else:
                self.pending = secrets.token_hex(16)
                tree = self.saved(plan)
                reply = self.call(
                    "prepare",
                    key=self.pending,
                    plan=asdict(replace(plan, suffix="")),
                    picked=picked or {},
                    tree=asdict(tree) if tree else None,
                )
        except (OSError, DraftError) as error:
            if not checking and isinstance(error, DraftError):
                self.pending = None
                raise
            raise ValueError(f"{error} Press F5 to check the original request.") from error
        if reply["status"] == "cancelled":
            self.pending = None
            raise ValueError("The request did not reach the host. Check the destination and try again.")
        if reply["status"] not in ("ok", "error"):
            raise ValueError("Remote result unconfirmed. Press F5 to check the original request.")
        if plan.base and reply.get("tree"):
            self.created[plan.folder, plan.base] = decode_tree(reply["tree"])
        if reply["status"] == "error":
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
        target = replace(self.target, path=str(absolute(reply["cwd"])))
        # Never execute a command supplied by the remote peer on this computer.
        resume = ["on-remote", "--cwd", target.path, "--", "atowm-action-codex", "resume", session]
        task = Task(uid(), " ".join(plan.prompt.split())[:72], target.uri, str(HOME), resume)
        skills = reply["skills"]
        program = ["atowm-take-action", session, json.dumps(skills), "{}"]
        argv = terminal_command(target.uri, program)
        argv[1:1] = ["--class", "atowm-action"]
        self.pending = None
        return Prepared(task, session, argv, skills)
