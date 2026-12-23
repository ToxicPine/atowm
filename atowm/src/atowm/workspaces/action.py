"""Interpret a draft without changing the filesystem. Only staging creates a checkout."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from uuid import UUID

from atowm_common import DEFAULT_TERMINAL
from atowm_common.projects import DirectoryError, DirectoryIssue
from atowm_viewer import Target

from atowm.autocomplete import Autocomplete
from atowm.codex.client import Server, SignedOut, run
from atowm.environment import HOME
from atowm.model import Task, terminal_command, uid
from atowm.projects import (
    NotRepository,
    Project,
    RemoteBranch,
    Worktree,
    WorktreeBase,
    WorktreeCreated,
    base_name,
    directory,
    git,
    short_path,
)
from atowm.workspaces.action_server import ActionOptions, Skill, skill_hints, stage

ROUTING = """folder: the directory or project actually requested, preserving explicit paths. Use an empty
string when no location is mentioned. Do not invent a directory. Use a project name for a
named repo. Set ambiguous if the location is unclear or more than one is requested.
fresh: whether the user wants a NEW isolated Git worktree. Default false. Use true for
independent implementation work in a repo if isolation is appropriate, never for inspecting
or editing existing uncommitted changes. base: the requested base branch, preserving
remote prefixes and exact refs, or an empty string."""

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


def parse(
    text: str, *, check_paths: bool = True, is_dir: Callable[[Path], bool] = Path.is_dir
) -> tuple[set[str], str]:
    prompt = text.strip()
    used: set[str] = set()
    while match := PREFIX.match(prompt):
        word = match[1]
        if word not in COMMANDS:
            if check_paths and word != "/" and is_dir(Path(word)):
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


@dataclass(frozen=True)
class Plan:
    folder: Path
    detail: str
    base: WorktreeBase | None
    prompt: str
    suffix: str


@dataclass(frozen=True)
class Location:
    folder: str
    fresh: bool
    base: str


def recommend(
    text: str, commands: set[str], current: Path, autocomplete: Autocomplete, *, local: Path
) -> tuple[Location, str]:
    if "/here" in commands:
        return Location("", False, ""), ""
    try:
        result = autocomplete.complete(
            text,
            local,
            instructions=ROUTING,
            fields=dict(folder=str, ambiguous=bool, fresh=bool, base=str),
            context=dict(current=str(current)),
        )
    except SignedOut:
        raise
    except (OSError, ValueError) as error:
        raise ValueError(f"{error} Start with /here to use the current folder.") from error
    data = result.fields
    if data["ambiguous"]:
        raise DraftError("Include one project name or a full folder path.")
    fresh = "/worktree" in commands or (data["fresh"] and "/review" not in commands)
    return Location(data["folder"].strip(), fresh, data["base"].strip()), result.suffix


def resolve(
    location: Location, current: Path, projects: list[str], previous: Path | None
) -> tuple[Path, str, WorktreeBase | None]:
    folder = location.folder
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
    if not location.fresh:
        path, detail = current_location(path)
        return path, detail, None
    project = Project.inspect(path)
    try:
        base = project.resolve_base(location.base, preserve_subdir=True)
    except ValueError as error:
        raise DraftError(str(error)) from error
    label = base_name(base)
    if isinstance(base, RemoteBranch):
        label = f"latest {label}"
    return path, f"New worktree from {label}", base


@dataclass
class Prepared:
    task: Task
    session: str
    argv: list[str]


type Staged = tuple[Path, str, list[dict[str, str]]]


@dataclass(frozen=True)
class Pending:
    key: str
    request: dict[str, object]


class Preparation:
    """Retain only checkouts created by this composer, never adopt another workspace's tree."""

    target: Target | None = None
    pending: Pending | None = None
    remote_claim = False

    def __init__(
        self, options: ActionOptions, initial: Path = HOME, projects: list[str] | None = None
    ) -> None:
        self.options = options
        self.initial = initial
        self.projects = projects or []
        self.created: dict[tuple[Path, WorktreeBase], Worktree] = {}

    def home(self) -> tuple[Path, str]:
        return current_location(self.initial)

    def is_dir(self, path: Path) -> bool:
        return path.is_dir()

    def resolve(
        self, location: Location, current: Path, previous: Path
    ) -> tuple[Path, str, WorktreeBase | None]:
        return resolve(location, current, self.projects, previous)

    def infer(
        self, text: str, current: Path, autocomplete: Autocomplete, previous: Path | None = None
    ) -> Plan:
        commands, prompt = parse(text, is_dir=self.is_dir)
        location, suffix = recommend(
            text, commands, current, autocomplete, local=HOME if self.target else current
        )
        path, detail, base = self.resolve(location, current, previous or current)
        return Plan(path, detail, base, prompt, suffix)

    def skills(self, path: Path) -> dict[str, Skill]:
        return skill_hints(path, self.options)

    def saved(self, plan: Plan) -> Worktree | None:
        return self.created.get((plan.folder, plan.base)) if plan.base else None

    def stage(self, plan: Plan, picked: dict[str, Path] | None) -> Staged:
        folder = plan.folder
        tree = self.saved(plan)
        if tree is None and directory(folder) != folder:
            raise ValueError("The destination changed. Check the location and try again.")
        if plan.base:
            if tree is None:
                # A stale preview must not trigger a fetch or create a checkout after logout.
                run(folder, Server.require_access, home=self.options.codexHome)
                try:
                    tree = Project.inspect(folder).create_worktree(
                        plan.base, uid(), preserve_subdir=True
                    )
                except WorktreeCreated as error:
                    self.created[folder, plan.base] = error.tree
                    raise
                self.created[folder, plan.base] = tree
            # Repository skills move with the checkout. Global skills stay put.
            if picked:
                root = tree.source_root
                picked = {
                    name: tree.path / path.relative_to(root) if path.is_relative_to(root) else path
                    for name, path in picked.items()
                }
        elif current_location(folder)[1] != plan.detail:
            raise ValueError("The checkout changed. Check the location and try again.")
        try:
            cwd = tree.cwd() if tree else folder
            thread, skills = stage(cwd, plan.prompt, self.options, picked)
            session = str(UUID(thread))
        except SignedOut as error:
            if tree:
                raise SignedOut(
                    f"{error} Worktree saved at {short_path(str(tree.path))}.",
                    rejected=error.rejected,
                    started=error.started,
                ) from error
            raise
        except DirectoryError:
            raise
        except (OSError, ValueError) as error:
            if tree:
                raise ValueError(f"Worktree saved at {short_path(str(tree.path))}. {error}") from error
            raise
        return cwd, session, skills

    def prepare(self, plan: Plan, picked: dict[str, Path] | None = None) -> Prepared:
        cwd, session, skills = self.stage(plan, picked)
        title = " ".join(plan.prompt.split())[:72]
        # Only the desktop builds commands. History always resumes the chat.
        program = ["atowm-take-action", session, json.dumps(skills), json.dumps(asdict(self.options))]
        if self.target:
            uri = replace(self.target, path=str(cwd)).uri
            resume = ["on-remote", "--cwd", str(cwd), "--"]
            if self.remote_claim:
                program.insert(1, "--claim")
                resume.extend(["atowm-take-action", "--resume", session])
            else:
                resume.extend(["atowm-action-codex", "resume", session])
            task = Task(uid(), title, uri, str(HOME), resume)
            argv = terminal_command(uri, program)
        else:
            tree = self.saved(plan)
            task = Task(
                tree.task_id if tree else uid(),
                title,
                str(plan.folder),
                str(cwd),
                self.options.resume(session),
            )
            argv = [DEFAULT_TERMINAL, "--", *program]
        argv[1:1] = ["--class", "atowm-action"]
        return Prepared(task, session, argv)
