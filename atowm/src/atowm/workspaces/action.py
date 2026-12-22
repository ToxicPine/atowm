"""Interpret a draft without changing the filesystem. Only prepare() creates a checkout."""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

from atowm_common import DEFAULT_TERMINAL

from atowm.environment import HOME
from atowm.model import Task, uid
from atowm.projects import Project, directory, git, short_path
from atowm.schema import check

COMMANDS = {
    "/worktree": "Start in a fresh Git checkout",
    "/here": "Use the current folder and checkout",
    "/review": "Review uncommitted changes",
    "/plan": "Plan the work without making changes",
}
TOKEN = re.compile(r"(?<!\S)(?:\$[\w.-]*|/[a-z]*)$")
PREFIX = re.compile(r"^(/\w+)(?:\s+|$)")


def bridge(cwd: Path, op: str, **params: str) -> dict[str, Any]:
    try:
        result = subprocess.run(
            ["atowm-codex-action"],
            cwd=cwd,
            input=json.dumps(dict(op=op, **params)),
            capture_output=True,
            text=True,
            timeout=25,
        )
    except FileNotFoundError as error:
        raise ValueError("Enable the atowm Codex launcher to use Take Action.") from error
    except subprocess.TimeoutExpired as error:
        raise ValueError("Codex took too long to respond.") from error
    if result.returncode:
        try:
            detail = json.loads(result.stderr.splitlines()[-1])["error"]
        except (IndexError, KeyError, ValueError, TypeError):
            detail = "Check your Codex login and app-server."
        raise ValueError(detail)
    return json.loads(result.stdout)


def locate(folder: str, current: Path, projects: list[str]) -> Path:
    if not folder:
        return directory(current)
    if not folder.isprintable() or "://" in folder:
        raise ValueError("Choose a local directory.")
    path = Path(folder)
    if path.is_absolute() or folder.startswith("~"):
        return directory(path)
    if "/" in folder or folder in (".", ".."):
        return directory(current / path)

    # A named project may live beside the current project or another saved
    # checkout. Only inspect direct children. Never guess between two matches.
    known = {Path(p) for p in projects if not p.startswith("ssh://")} | {current}
    candidates = {p for p in known if p.name.casefold() == folder.casefold()}
    if not candidates:
        for parent in {current, HOME, *(p.parent for p in known if p != HOME)}:
            try:
                candidates.update(
                    child
                    for child in parent.iterdir()
                    if child.name.casefold() == folder.casefold() and child.is_dir()
                )
            except OSError:
                continue
    if len(candidates) > 1:
        raise ValueError(f"Several folders match {folder}. Include the full path.")
    return directory(next(iter(candidates), current / folder))


@dataclass(frozen=True)
class Plan:
    folder: Path
    branch: str
    base: str | None
    prompt: str
    suffix: str

    @property
    def detail(self) -> str:
        if self.base:
            name = self.base.removeprefix("refs/heads/").removeprefix("refs/remotes/")
            return f"New worktree from {name}"
        return self.branch or "Current folder"


def infer(text: str, current: Path, projects: list[str]) -> Plan:
    prompt = text.strip()
    commands = set()
    while (match := PREFIX.match(prompt)) and match[1] in COMMANDS:
        commands.add(match[1])
        prompt = prompt[match.end() :]
    if "/here" in commands and "/worktree" in commands:
        raise ValueError("Choose either /here or /worktree.")
    if not prompt and "/review" not in commands:
        raise ValueError("Describe what Codex should do.")
    if "/review" in commands:
        prompt = (
            "Review the uncommitted changes. Report findings without editing files. " + prompt
        ).strip()
    if "/plan" in commands:
        prompt = "Make a plan without changing files. " + prompt
    data = bridge(current, "infer", text=text, current=str(current))
    check(
        data,
        dict(folder=str, ambiguous=bool, fresh=bool, base=str, suffix=str, confidence=(int, float)),
        "Codex suggestion",
    )
    here = "/here" in commands
    if data["ambiguous"] and not here:
        raise ValueError("Include one project name or a full folder path.")
    path = locate("" if here else data["folder"].strip(), current, projects)
    project = Project.inspect(path)
    base = None
    if "/worktree" in commands or (data["fresh"] and not here and "/review" not in commands):
        name = data["base"].strip() or project.branch
        base = next(
            (
                ref
                for ref in (name, f"refs/heads/{name}", f"refs/remotes/{name}")
                if ref in project.branches
            ),
            None,
        )
        if not base:
            raise ValueError(f"Choose an existing base branch in {short_path(str(path))}.")
    suffix = data["suffix"]
    if not (0.85 <= data["confidence"] <= 1 and suffix.isprintable() and len(suffix) <= 120):
        suffix = ""
    return Plan(path, project.branch, base, prompt, suffix)


def prepare(plan: Plan) -> tuple[Task, list[str]]:
    task_id = uid()
    folder = directory(plan.folder)
    if plan.base:
        root = Path(git(folder, "rev-parse", "--show-toplevel").rstrip("\n"))
        checkout = Project.inspect(folder).checkout("new", plan.base, task_id)
    else:
        checkout = root = folder
    try:
        cwd = directory(checkout / folder.relative_to(root))
        staged = bridge(cwd, "stage", text=plan.prompt)
        session = str(UUID(staged["thread"]))
        command = [DEFAULT_TERMINAL, "--", "atowm-codex", "resume", session]
        task = Task(task_id, " ".join(plan.prompt.split())[:72], str(folder), str(cwd), command)
        # History only resumes. The initial turn is exclusive to this first launch.
        launch = [
            DEFAULT_TERMINAL,
            "--class",
            "atowm-action",
            "--",
            "atowm-codex-action",
            session,
            json.dumps(staged["skills"]),
        ]
        return task, launch
    except (OSError, ValueError) as error:
        if plan.base:
            raise ValueError(f"Worktree saved at {short_path(str(checkout))}. {error}") from error
        raise
