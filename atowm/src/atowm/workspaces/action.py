"""Interpret a draft without changing the filesystem. Only prepare() creates a checkout."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from uuid import UUID

from atowm_common import DEFAULT_TERMINAL
from atowm_common.projects import DirectoryError, DirectoryIssue

from atowm.autocomplete import Autocomplete
from atowm.environment import HOME
from atowm.model import Task, uid
from atowm.projects import NotRepository, Project, directory, git, short_path
from atowm.workspaces.action_server import ActionOptions, stage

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
TOKEN = re.compile(r"(?<![\w$])\$[\w.:-]*$|(?<!\S)/[a-z]*$")
PREFIX = re.compile(r"(/[-\w]*)(?:\s+|$)")


class DraftError(ValueError):
    """A correction the user can make in the editor."""


def command_choices(used: set[str]) -> dict[str, str]:
    excluded = used.copy()
    if "/worktree" in used:
        excluded.update(("/here", "/review"))
    if used.intersection(("/here", "/review")):
        excluded.add("/worktree")
    return {word: hint for word, hint in COMMANDS.items() if word not in excluded}


def parse(text: str, *, check_paths: bool = True) -> tuple[set[str], str]:
    prompt = text.strip()
    used: set[str] = set()
    while match := PREFIX.match(prompt):
        word = match[1]
        if word not in COMMANDS:
            if check_paths and word != "/" and Path(word).is_dir():
                break
            raise DraftError(f"Unknown command {word}.")
        if word not in command_choices(used):
            raise DraftError(f"Remove the duplicate or conflicting command {word}.")
        used.add(word)
        prompt = prompt[match.end() :]
    if (not prompt or prompt == "$") and "/review" not in used:
        raise DraftError("Describe what Codex should do.")
    if "/review" in used:
        prompt = (
            "Review the uncommitted changes. Report findings without editing files. " + prompt
        ).strip()
    if "/plan" in used:
        prompt = "Make a plan without changing files. " + prompt
    return used, prompt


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
    candidates = {p.resolve() for p in candidates if p.is_dir()}
    if len(candidates) > 1:
        raise DraftError(f"Several folders match {folder}. Include the full path.")
    return directory(next(iter(candidates), current / folder))


def current_location(folder: Path) -> tuple[Path, str]:
    path = directory(folder)
    try:
        branch = git(path, "branch", "--show-current").strip()
    except NotRepository:
        return path, "Folder"
    return path, f"Checkout on {branch or 'detached HEAD'}"


def worktree_root(folder: Path, base: str) -> Path:
    root = Path(git(folder, "rev-parse", "--show-toplevel").rstrip("\n"))
    relative = folder.relative_to(root)
    if relative.parts:
        try:
            if git(root, "cat-file", "-t", f"{base}:{relative}").strip() == "tree":
                return root
        except ValueError:
            pass
        raise DraftError(f"Choose a base branch containing {relative}.")
    return root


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
    commands, prompt = parse(text)
    if "/here" in commands:
        path, detail = current_location(current)
        return Plan(path, detail, None, prompt, "")
    try:
        result = autocomplete.complete(
            text,
            current,
            instructions=ROUTING,
            fields=dict(folder=str, ambiguous=bool, fresh=bool, base=str),
            context=dict(current=str(current)),
        )
    except (OSError, ValueError) as error:
        raise ValueError(f"{error} Start with /here to use the current folder.") from error
    data = result.fields
    if data["ambiguous"]:
        raise DraftError("Include one project name or a full folder path.")
    folder = data["folder"].strip()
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
    if "/worktree" not in commands and (not data["fresh"] or "/review" in commands):
        path, detail = current_location(path)
        return Plan(path, detail, None, prompt, result.suffix)
    project = Project.inspect(path)
    name = data["base"].strip() or project.branch
    for ref in (name, f"refs/heads/{name}", f"refs/remotes/{name}"):
        if ref in project.branches:
            worktree_root(path, ref)
            label = ref.removeprefix("refs/heads/").removeprefix("refs/remotes/")
            return Plan(path, f"New worktree from {label}", ref, prompt, result.suffix)
    raise DraftError(f"Choose an existing base branch in {short_path(str(path))}.")


@dataclass
class Prepared:
    task: Task
    session: str
    argv: list[str]


class Preparation:
    """Retain only checkouts created by this composer, never adopt another workspace's tree."""

    def __init__(self, options: ActionOptions) -> None:
        self.options = options
        self.created: dict[tuple[Path, str], tuple[str, Path]] = {}

    def prepare(self, plan: Plan, picked: dict[str, Path] | None = None) -> Prepared:
        folder = directory(plan.folder)
        if folder != plan.folder:
            raise ValueError("The destination changed. Check the location and try again.")
        if plan.base:
            root = worktree_root(folder, plan.base)
            relative = folder.relative_to(root)
            key = (folder, plan.base)
            if key in self.created:
                task_id, checkout = self.created[key]
                if git(checkout, "branch", "--show-current").strip() != f"atowm/{task_id}":
                    raise ValueError("The saved worktree changed. Check its branch before retrying.")
            else:
                task_id = uid()
                checkout = Project.inspect(folder).checkout("new", plan.base, task_id)
                self.created[key] = task_id, checkout
            # Repository skills move with the checkout. Global skills stay put.
            if picked:
                picked = {
                    name: checkout / path.relative_to(root) if path.is_relative_to(root) else path
                    for name, path in picked.items()
                }
        else:
            if current_location(folder)[1] != plan.detail:
                raise ValueError("The checkout changed. Check the location and try again.")
            task_id, checkout, relative = uid(), folder, Path()
        try:
            cwd = directory(checkout / relative)
            if not cwd.is_relative_to(checkout):
                raise ValueError("The destination is outside the checkout.")
            thread, skills = stage(cwd, plan.prompt, self.options, picked)
            session = str(UUID(thread))
        except (OSError, ValueError) as error:
            if plan.base:
                raise ValueError(f"Worktree saved at {short_path(str(checkout))}. {error}") from error
            raise
        command = self.options.resume(session)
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
            json.dumps(asdict(self.options)),
        ]
        return Prepared(task, session, launch)
