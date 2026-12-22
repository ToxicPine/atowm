"""Project discovery and checkout materialisation. Paths never pass through a shell."""

from __future__ import annotations

import os
import signal
import subprocess
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from atowm_common.projects import DirectoryError, DirectoryIssue, check_directory

from atowm.environment import HOME, INHERITED, UNTRANSLATED


class NotRepository(ValueError):
    """Git established that this is a plain directory."""


def git(path: Path, *args: str, timeout: int | None = 10) -> str:
    # Discovery and remote checkout recognize specific Git diagnostics.
    env = UNTRANSLATED if args[0] in ("rev-parse", "fetch") or "--show-current" in args else INHERITED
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
    if args[0] == "config" and result.returncode == 1 and not result.stderr:
        return ""  # No matching configuration keys.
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
    if not task_id or task_id in (".", "..") or "/" in task_id:
        raise ValueError("Invalid workspace identifier.")
    return HOME / ".atowm" / "worktrees" / task_id


def remote_error(error: Exception) -> str:
    """Keep actionable advice in the preview and URLs with credentials out of history."""
    reason = str(error).lower()
    if isinstance(error, TimeoutError) or any(
        text in reason
        for text in (
            "could not resolve",
            "failed to connect",
            "timed out",
            "connection refused",
            "network is unreachable",
        )
    ):
        return "Check the network and remote host."
    if any(
        text in reason
        for text in (
            "authentication failed",
            "permission denied",
            "could not read username",
            "could not read password",
        )
    ):
        return "Check Git credentials or SSH access."
    if "cannot lock ref" in reason:
        return "Check for another Git operation or a stale lock."
    return "Check URL and permissions."


@dataclass(frozen=True)
class RemoteBranch:
    remote: str
    branch: str

    @property
    def name(self) -> str:
        return f"{self.remote}/{self.branch}"

    def fetch(self, path: Path, tracking: str | None = None) -> str:
        source = f"refs/heads/{self.branch}"
        # Never invent a tracking name. A single-branch clone may not map
        # this head at all, or the apparent destination may track another head.
        dest = tracking or f"refs/atowm/fetch/{uuid.uuid4().hex}"
        try:
            # Pin the commit reported by this fetch. Another worktree can fetch
            # concurrently, and even an up-to-date ref needs a porcelain record.
            result = git(
                path,
                "fetch",
                "--porcelain",
                "--verbose",
                "--no-tags",
                "--no-prune",
                "--no-write-fetch-head",
                "--no-recurse-submodules",
                "--refmap=",
                "--",
                self.remote,
                f"+{source}:{dest}",
                timeout=60,
            )
        except (OSError, ValueError) as error:
            if f"fatal: couldn't find remote ref {source}" in str(error).splitlines():
                raise MissingBase(self) from error
            raise ValueError(f"{remote_error(error)} ({self.name})") from error
        for line in result.splitlines():
            # The first character is a space for a fast-forward.
            fields = line[1:].split()
            if len(fields) == 3 and fields[2] == dest:
                if not tracking:
                    git(path, "update-ref", "-d", dest, fields[1])
                return fields[1]
        raise ValueError(f"Git did not report a commit for {self.name}. Try again.")


# A local ref and a remote head may have the same display name.
type WorktreeBase = str | RemoteBranch


def base_name(base: WorktreeBase) -> str:
    return base.name if isinstance(base, RemoteBranch) else base.removeprefix("refs/heads/")


class MissingBase(ValueError):
    """Only a confirmed deletion should invalidate a user's selection."""

    def __init__(self, base: WorktreeBase) -> None:
        self.base = base
        super().__init__(f"Branch removed. Choose another base instead of {base_name(base)}.")


class WorktreeCreated(ValueError):
    """A later step failed after Git registered the requested worktree."""

    def __init__(self, tree: Worktree, detail: str) -> None:
        self.tree = tree
        super().__init__(f"Worktree saved at {short_path(str(tree.path))}. {detail}")


@dataclass(frozen=True)
class Worktree:
    """A successful checkout. Retain this handle if a later launch step can be retried."""

    task_id: str
    path: Path
    source_root: Path
    subdir: Path

    def cwd(self) -> Path:
        """Revalidate the original registration and destination without another fetch or add."""
        tree = directory(self.path)
        common = git(
            self.source_root, "rev-parse", "--path-format=absolute", "--git-common-dir"
        ).removesuffix("\n")
        identity = git(
            tree,
            "rev-parse",
            "--path-format=absolute",
            "--show-toplevel",
            "--git-common-dir",
            "--symbolic-full-name",
            "HEAD",
        )
        if tree != self.path or identity != f"{tree}\n{common}\nrefs/heads/atowm/{self.task_id}\n":
            raise ValueError("The saved worktree changed. Check its branch before retrying.")
        folder = directory(tree / self.subdir)
        if not folder.is_relative_to(tree):
            raise ValueError("The destination is outside the checkout.")
        return folder


def ref_match(pattern: str, ref: str) -> str | None:
    """Return the part matched by a Git refspec's single wildcard."""
    before, star, after = pattern.partition("*")
    if not star:
        return "" if ref == pattern else None
    end = len(ref) - len(after)
    if end >= len(before) and ref.startswith(before) and ref.endswith(after):
        return ref[len(before) : end]
    return None


def tracking_branches(root: Path, refs: list[str]) -> dict[RemoteBranch, str]:
    """Reverse configured fetch refspecs. Discover ambiguous names directly on the server."""
    specs = git(root, "config", "--null", "--get-regexp", r"^remote\..*\.fetch$")
    rules = []
    excluded: dict[str, list[str]] = {}
    for record in specs.split("\0"):
        if not record:
            continue
        key, value = record.split("\n", 1)
        remote = key.removeprefix("remote.").removesuffix(".fetch")
        if value.startswith("^"):
            excluded.setdefault(remote, []).append(value[1:])
        else:
            source, _, dest = value.removeprefix("+").partition(":")
            if dest:
                rules.append((remote, source, dest))

    result = {}
    for ref in refs:
        matches = set()
        for remote, source, dest in rules:
            if (part := ref_match(dest, ref)) is None:
                continue
            head = source.replace("*", part)
            if not any(ref_match(rule, head) is not None for rule in excluded.get(remote, ())):
                matches.add((remote, head))
        if len(matches) == 1:
            remote, head = matches.pop()
            if head.startswith("refs/heads/"):
                result[RemoteBranch(remote, head.removeprefix("refs/heads/"))] = ref
    return result


class BranchListing:
    """One read-only request. Stop Git and its transport even during SSH setup."""

    def __init__(self) -> None:
        self.cancelled = False
        self.process: subprocess.Popen[bytes] | None = None

    def cancel(self) -> None:
        self.cancelled = True
        process = self.process
        if process and process.returncode is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def read(self, path: Path, remote: str) -> str:
        if self.cancelled:
            return ""
        with subprocess.Popen(
            ["git", "-C", str(path), "ls-remote", "--heads", "--", remote],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
            env={**UNTRANSLATED, "GIT_TERMINAL_PROMPT": "0"},
        ) as process:
            self.process = process
            if self.cancelled:
                self.cancel()
            try:
                stdout, stderr = process.communicate(timeout=30)
            except subprocess.TimeoutExpired as exc:
                self.cancel()
                raise TimeoutError from exc
            finally:
                self.process = None
            if process.returncode:
                raise ValueError(os.fsdecode(stderr))
            return os.fsdecode(stdout)


@dataclass
class Project:
    path: Path
    worktrees: list[str]
    branches: list[str]
    branch: str = ""
    remotes: list[str] = field(default_factory=list)
    tracking: dict[RemoteBranch, str] = field(default_factory=dict)
    root: Path | None = None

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
        remotes = git(root, "remote").splitlines()
        refs = git(root, "for-each-ref", "--format=%(refname)%09%(symref)", "refs/heads", "refs/remotes")
        branches = []
        tracked = []
        for line in refs.splitlines():
            ref, symbolic = line.split("\t")
            if not symbolic:
                (branches if ref.startswith("refs/heads/") else tracked).append(ref)
        current = git(root, "branch", "--show-current").strip()
        branches.sort(key=lambda b: b != f"refs/heads/{current}")
        tracking = tracking_branches(root, tracked) if remotes and tracked else {}
        return cls(path, worktrees, branches, current, remotes, tracking, root)

    def list_remote(self, remote: str, request: BranchListing | None = None) -> list[RemoteBranch]:
        if remote not in self.remotes:
            raise ValueError("Choose a configured Git remote.")
        try:
            refs = (request or BranchListing()).read(self.path, remote)
        except (OSError, ValueError) as error:
            raise ValueError(f"{remote_error(error)} ({remote})") from error
        return [
            RemoteBranch(remote, ref.removeprefix("refs/heads/"))
            for line in refs.splitlines()
            if (ref := line.partition("\t")[2]).startswith("refs/heads/")
        ]

    def resolve_base(self, name: str = "", *, preserve_subdir: bool = False) -> WorktreeBase:
        """Resolve user input from this inspection only. Never guess between two display names."""
        if not name:
            name = f"refs/heads/{self.branch}"
        full = name.startswith("refs/")
        local = name if full else f"refs/heads/{name}"
        candidates: list[WorktreeBase] = [local] if local in self.branches else []
        candidates.extend(
            head for head, ref in self.tracking.items() if (ref if full else head.name) == name
        )
        if not candidates:
            raise ValueError(f"Choose an existing base branch in {short_path(str(self.path))}.")
        if len(candidates) != 1:
            raise ValueError(f"Ambiguous branch {name}. Specify the full Git ref.")
        base = candidates[0]
        # Remote contents are only authoritative after the fetch at submission.
        if preserve_subdir and isinstance(base, str):
            self._subdir(base)
        return base

    def _subdir(self, revision: str) -> Path:
        if self.root is None:
            raise ValueError("Choose a Git project.")
        relative = self.path.relative_to(self.root)
        if not relative.parts:
            return relative
        try:
            if git(self.path, "cat-file", "-t", f"{revision}:{relative}").strip() == "tree":
                return relative
        except ValueError:
            pass
        raise ValueError(f"Choose a base branch containing {relative}.")

    def create_worktree(
        self, base: WorktreeBase, task_id: str, *, preserve_subdir: bool = False
    ) -> Worktree:
        """Run on a worker. Validate the exact commit before creating any branch or checkout."""
        if self.root is None:
            raise ValueError("Choose a Git project.")
        target = worktree_path(task_id)
        branch = f"atowm/{task_id}"
        if f"refs/heads/{branch}" in self.branches:
            raise ValueError(f"Branch already exists: {branch}")
        if target.exists() or target.is_symlink():
            raise ValueError(f"Worktree destination already exists: {short_path(str(target))}")
        if isinstance(base, RemoteBranch):
            if base.remote not in self.remotes:
                raise ValueError("The remote changed. Refresh the project and try again.")
            git(self.path, "check-ref-format", f"refs/heads/{base.branch}")
            commit = base.fetch(self.path, self.tracking.get(base))
        elif base in self.branches:
            try:
                commit = git(self.path, "show-ref", "--hash", "--verify", base).strip()
            except ValueError as error:
                if not git(self.path, "for-each-ref", "--count=1", base):
                    raise MissingBase(base) from error
                raise
        elif base.startswith("refs/heads/"):
            raise MissingBase(base)
        else:
            raise ValueError("That branch is unavailable. Refresh the project and try again.")
        subdir = self._subdir(commit) if preserve_subdir else Path()
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Never interrupt a checkout that may already have created its branch.
        args = ("worktree", "add", "--quiet", "--no-track", "-b", branch, str(target), commit)
        tree = Worktree(task_id, target, self.root, subdir)
        try:
            git(self.path, *args, timeout=None)
        except ValueError as error:
            # A post-checkout hook can fail after Git has finished the checkout.
            # Never offer a retry in an unrelated or incomplete directory.
            try:
                tree.cwd()
            except (OSError, ValueError):
                raise error from None
            raise WorktreeCreated(tree, f"Check the checkout setup. {error}") from error
        return tree

    def checkout(self, mode: str, choice: WorktreeBase | None, task_id: str) -> Path:
        if mode == "current":
            return directory(self.path)
        if mode == "existing" and isinstance(choice, str) and choice in self.worktrees:
            return directory(choice)
        if mode == "new" and choice:
            return self.create_worktree(choice, task_id).path
        raise ValueError("That checkout is unavailable. Refresh the project and try again.")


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
