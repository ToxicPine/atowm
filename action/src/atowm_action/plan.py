"""Find where a request belongs, and prepare the folder and chat it runs in."""

from __future__ import annotations

import secrets
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from atowm_common.projects import DirectoryError, DirectoryIssue

from atowm_action.chats import Taken, submit
from atowm_action.codex import Server, SignedOut, run
from atowm_action.environment import HOME
from atowm_action.projects import (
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
class Location:
    folder: str
    fresh: bool
    base: str


def resolve(
    location: Location, current: Path, projects: list[str], previous: Path
) -> tuple[Path, str, WorktreeBase | None]:
    folder = location.folder
    try:
        path = locate(folder, current, projects)
    except DirectoryError as error:
        # A partial project name is common while typing. Keep a verified folder,
        # but always use the new draft's prompt, checkout instructions and suffix.
        if not folder or error.issue != DirectoryIssue.MISSING:
            raise
        try:
            path = directory(previous)
        except DirectoryError:
            path = directory(current)
    if not location.fresh:
        path, detail = current_location(path)
        return path, detail, None
    project = Project.inspect(path)
    try:
        base = project.resolve_base(location.base)
    except ValueError as error:
        raise DraftError(str(error)) from error
    label = base_name(base)
    if isinstance(base, RemoteBranch):
        label = f"latest {label}"
    return path, f"New worktree from {label}", base


@dataclass
class Plan:
    """What to start, and the checkout it already has. A retry must use that one again."""

    folder: Path
    detail: str
    base: WorktreeBase | None
    prompt: str
    tree: Worktree | None = None

    def checkout(self, base: WorktreeBase) -> Worktree:
        # A stale preview must not trigger a fetch or create a checkout after logout.
        run(self.folder, Server.require_access)
        try:
            return Project.inspect(self.folder).create_worktree(base, secrets.token_hex(6))
        except WorktreeCreated as error:
            self.tree = error.tree
            raise

    def stage(self, key: str, picked: dict[str, Path], chat: Callable[[Path], str]) -> tuple[Path, str]:
        """Leave the request in the dialog's chat, which `chat` finds or creates."""
        if self.tree is None and directory(self.folder) != self.folder:
            raise ValueError("The destination changed. Check the location and try again.")
        if self.base:
            tree = self.tree = self.tree or self.checkout(self.base)
            # Repository skills move with the checkout. Global skills stay put.
            root = tree.source_root
            picked = {
                name: tree.path / path.relative_to(root) if path.is_relative_to(root) else path
                for name, path in picked.items()
            }
        elif current_location(self.folder)[1] != self.detail:
            raise ValueError("The checkout changed. Check the location and try again.")
        try:
            cwd = self.tree.cwd() if self.tree else self.folder
            thread = chat(cwd)
            submit(cwd, thread, key, self.prompt, picked)
            return cwd, thread
        except (SignedOut, DirectoryError, Taken):
            raise
        except (OSError, ValueError) as error:
            if self.tree:
                saved = short_path(str(self.tree.path))
                raise ValueError(f"Worktree saved at {saved}. {error}") from error
            raise
