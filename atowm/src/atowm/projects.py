"""Project discovery and checkout materialisation. Paths never pass through a shell."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from atowm_common.projects import DirectoryError, DirectoryIssue, check_directory

from atowm.environment import HOME, INHERITED, UNTRANSLATED


class NotRepository(ValueError):
    """Git established that this is a plain directory."""


def git(path: Path, *args: str, timeout: int | None = 10) -> str:
    # Only discovery probes interpret Git's diagnostics.
    env = UNTRANSLATED if args[:1] == ("rev-parse",) or "--show-current" in args else INHERITED
    try:
        result = subprocess.run(
            ["git", "-C", str(path), *args],
            capture_output=True,
            env={**env, "GIT_TERMINAL_PROMPT": "0"},
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        # A stalled rev-parse must not be mistaken for a non-Git directory.
        raise TimeoutError("Git timed out while checking the project. Try again.") from exc
    if result.returncode:
        reason = result.stderr.decode(errors="replace").strip() or "Git command failed"
        if reason.startswith("fatal: not a git repository ("):
            raise NotRepository(reason)
        raise ValueError(reason)
    return os.fsdecode(result.stdout)


def short_path(path: str) -> str:
    try:
        return str(Path("~") / Path(path).relative_to(HOME))
    except ValueError:
        return path


def directory(path: str | Path) -> Path:
    if not path:
        raise ValueError("Choose an existing project directory")
    folder = Path(path)
    if folder.parts[:1] == ("~",):
        folder = HOME.joinpath(*folder.parts[1:])
    try:
        folder = folder.expanduser()  # Another user's home, such as ~root.
    except RuntimeError as error:
        raise DirectoryError(DirectoryIssue.MISSING, folder) from error
    check_directory(folder)
    return folder.resolve()


def worktree_path(task_id: str) -> Path:
    return HOME / ".atowm" / "worktrees" / task_id


@dataclass
class Project:
    path: Path
    worktrees: list[str]
    branches: list[str]
    branch: str = ""

    @classmethod
    def inspect(cls, path: str | Path) -> Project:
        path = directory(path)
        try:
            root = Path(git(path, "rev-parse", "--show-toplevel").rstrip("\n"))
        except NotRepository:
            return cls(path, [], [])
        worktrees = []
        for record in git(root, "worktree", "list", "--porcelain", "-z").split("\0\0"):
            fields = record.split("\0")
            if not fields[0].startswith("worktree ") or "bare" in fields:
                continue
            tree = Path(fields[0][9:])
            if tree != root and tree.is_dir():
                worktrees.append(str(tree))
        branches = git(
            root, "for-each-ref", "--format=%(refname)", "refs/heads", "refs/remotes"
        ).splitlines()
        branches = [b for b in branches if not b.endswith("/HEAD")]
        current = git(root, "branch", "--show-current").strip()
        branches.sort(key=lambda b: b != f"refs/heads/{current}")
        return cls(path, worktrees, branches, current)

    def checkout(self, mode: str, choice: str | None, task_id: str) -> Path:
        if mode == "current":
            return directory(self.path)
        if mode == "existing" and choice and choice in self.worktrees:
            return directory(choice)
        if mode != "new" or not choice or choice not in self.branches:
            raise ValueError("That checkout is unavailable. Refresh the project and try again.")
        branch = f"atowm/{task_id}"
        if f"refs/heads/{branch}" in self.branches:
            raise ValueError(f"Branch already exists: {branch}")
        target = worktree_path(task_id)
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Never interrupt a checkout that may already have created its branch.
        args = ("worktree", "add", "--quiet", "--no-track", "-b", branch, str(target), choice)
        git(self.path, *args, timeout=None)
        return target


def matches(projects: list[str], query: str) -> list[str]:
    """Rank basename hits first, then path fragments and ordered abbreviations."""
    needle = query.strip().casefold()
    if not needle:
        return projects.copy()

    def rank(path: str) -> tuple[int, int]:
        full = path.casefold()
        name = Path(full).name
        for index, text in enumerate((name, full)):
            offset = text.find(needle)
            if offset != -1:
                return (0 if text == needle else 1 + 2 * index + int(offset > 0), offset)
        for index, text in enumerate((name, full)):
            letters = iter(text)
            if all(c in letters for c in needle):
                return (5 + index, len(text))
        return (7, 0)

    ranked = [(rank(p), p) for p in projects]
    return [p for score, p in sorted(ranked, key=lambda pair: pair[0]) if score[0] != 7]


def linked_head(cwd: str) -> Path | None:
    """A linked checkout has its own HEAD, even when registered as the project itself."""
    try:
        local, common = git(
            Path(cwd), "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir"
        ).splitlines()
    except NotRepository:
        return None
    return Path(local) / "HEAD" if local != common else None
