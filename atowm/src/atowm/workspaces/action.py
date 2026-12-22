"""Interpret a draft without changing the filesystem. Only prepare() creates a checkout."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from atowm_common import DEFAULT_TERMINAL
from atowm_common.projects import DirectoryError, DirectoryIssue

from atowm.autocomplete import Autocomplete
from atowm.environment import HOME
from atowm.model import Task, uid
from atowm.projects import Project, directory, git, short_path
from atowm.workspaces.action_server import resume_command, stage

ROUTING = """folder: the directory or project actually requested, preserving explicit paths. Use an empty
string when no location is mentioned. Do not invent a directory. Use a project name for a
named repo. Set ambiguous if the location is unclear or more than one is requested.
fresh: whether the user wants a NEW isolated Git worktree. Default false. Use true for
independent implementation work in a repo if isolation is appropriate, never for inspecting
or editing existing uncommitted changes. base: a requested base branch or empty string."""

COMMANDS = {
    "/worktree": "Start in a fresh Git checkout",
    "/here": "Use the current folder and checkout",
    "/review": "Review uncommitted changes",
    "/plan": "Plan the work without making changes",
}
TOKEN = re.compile(r"(?<!\S)(?:\$[\w.-]*|/[a-z]*)$")
PREFIX = re.compile(r"^(/\w+)(?:\s+|$)")


class DraftError(ValueError):
    """A correction the user can make in the editor."""


def locate(folder: str, current: Path, projects: list[str]) -> Path:
    if not folder:
        return directory(current)
    if not folder.isprintable() or "://" in folder:
        raise DraftError("Choose a local directory.")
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
        raise DraftError(f"Several folders match {folder}. Include the full path.")
    return directory(next(iter(candidates), current / folder))


def checkout_detail(project: Project, base: str | None) -> str:
    if base:
        name = base.removeprefix("refs/heads/").removeprefix("refs/remotes/")
        return f"New worktree from {name}"
    if project.branch:
        return f"Checkout on {project.branch}"
    if project.branches or project.worktrees:
        return "Checkout on detached HEAD"
    return "Folder"


@dataclass(frozen=True)
class Plan:
    folder: Path
    detail: str
    base: str | None
    prompt: str
    suffix: str


def infer(
    text: str,
    current: Path,
    projects: list[str],
    autocomplete: Autocomplete,
    previous: Path | None = None,
) -> Plan:
    prompt = text.strip()
    commands = set()
    while (match := PREFIX.match(prompt)) and match[1] in COMMANDS:
        commands.add(match[1])
        prompt = prompt[match.end() :]
    if "/here" in commands and "/worktree" in commands:
        raise DraftError("Choose either /here or /worktree.")
    if not prompt and "/review" not in commands:
        raise DraftError("Describe what Codex should do.")
    if "/review" in commands:
        prompt = (
            "Review the uncommitted changes. Report findings without editing files. " + prompt
        ).strip()
    if "/plan" in commands:
        prompt = "Make a plan without changing files. " + prompt
    result = autocomplete.complete(
        text,
        current,
        instructions=ROUTING,
        fields=dict(folder=str, ambiguous=bool, fresh=bool, base=str),
        context=dict(current=str(current)),
    )
    data = result.fields
    here = "/here" in commands
    if data["ambiguous"] and not here:
        raise DraftError("Include one project name or a full folder path.")
    folder = "" if here else data["folder"].strip()
    try:
        path = locate(folder, current, projects)
    except DirectoryError as error:
        # A partial project name is common while typing. Keep a verified folder,
        # but always use the new draft's prompt, checkout instructions and suffix.
        if not folder or error.issue != DirectoryIssue.MISSING:
            raise
        if previous and previous != current:
            try:
                path = directory(previous)
            except DirectoryError:
                path = directory(current)
        else:
            path = directory(current)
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
            raise DraftError(f"Choose an existing base branch in {short_path(str(path))}.")
    return Plan(path, checkout_detail(project, base), base, prompt, result.suffix)


def prepare(plan: Plan) -> tuple[Task, list[str]]:
    task_id = uid()
    project = Project.inspect(plan.folder)
    folder = project.path
    if folder != plan.folder or checkout_detail(project, plan.base) != plan.detail:
        raise ValueError("The checkout changed. Check the location and try again.")
    if plan.base:
        root = Path(git(folder, "rev-parse", "--show-toplevel").rstrip("\n"))
        checkout = project.checkout("new", plan.base, task_id)
    else:
        checkout = root = folder
    try:
        cwd = directory(checkout / folder.relative_to(root))
        thread, skills = stage(cwd, plan.prompt)
        session = str(UUID(thread))
        command = resume_command(session)
        task = Task(task_id, " ".join(plan.prompt.split())[:72], str(folder), str(cwd), command)
        # History only resumes. The initial turn is exclusive to this first launch.
        launch = [
            DEFAULT_TERMINAL,
            "--class",
            "atowm-action",
            "--",
            "atowm-take-action",
            session,
            json.dumps(skills),
        ]
        return task, launch
    except (OSError, ValueError) as error:
        if plan.base:
            raise ValueError(f"Worktree saved at {short_path(str(checkout))}. {error}") from error
        raise
