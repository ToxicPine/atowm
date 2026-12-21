"""Persistent workspaces and controller-saved launches."""

from __future__ import annotations

import json
import os
import secrets
import tempfile
import time
from dataclasses import dataclass, field, fields
from functools import cached_property, lru_cache
from pathlib import Path
from typing import Any, TypeIs, get_args

from atowm_common import DEFAULT_TERMINAL as DEFAULT_TERMINAL
from atowm_common.protocol import RUN_ACTIONS, InactiveState
from atowm_viewer import Target

from atowm.projects import short_path

TASK_ACTIONS = (*RUN_ACTIONS, "attention", "ack", "title", "remember", "close")
_INACTIVE_STATES = get_args(InactiveState)
SECTIONS = ("Pinned", "Active", "Working", "Snoozed")
LAST_WORKSPACE = "Create another workspace first with Super+N or Super+Shift+N."


def remote_project(uri: str) -> Target | None:
    if not uri.startswith("ssh://"):
        return None
    return _parse_remote(uri)


@lru_cache(maxsize=128)
def _parse_remote(uri: str) -> Target | None:
    try:
        return Target.parse(uri)
    except ValueError:
        return None  # A malformed saved address must not prevent shell startup.


def terminal_command(project: str, cwd: str = "", command: list[str] | None = None) -> list[str]:
    if remote_project(project):
        # Kitty owns a local SSH session, even if the guest also offers Kitty.
        argv = [DEFAULT_TERMINAL, "-o", "close_on_child_death=yes", "atowm-ssh"]
        if cwd:
            argv.extend(["--cwd", cwd])
        argv.append(project)
        if command:
            argv.extend(["--", *command])
        return argv
    return [DEFAULT_TERMINAL]


def uid() -> str:
    return secrets.token_hex(6)


def is_inactive(value: object) -> TypeIs[InactiveState]:
    return value in _INACTIVE_STATES


@dataclass(frozen=True)
class Timer:
    """Use monotonic time for the sidebar and Unix seconds for controllers."""

    monotonic: float
    started_at: int


@dataclass
class Task:
    id: str
    title: str
    project: str
    cwd: str
    command: list[str]
    status: str = "active"
    pinned: bool = False
    attention: str = ""
    run: Timer | InactiveState = "idle"

    @property
    def working(self) -> bool:
        return isinstance(self.run, Timer)

    @property
    def outcome(self) -> str:
        return "" if isinstance(self.run, Timer) or self.run == "idle" else self.run

    def snapshot(self) -> dict[str, object]:
        state = (
            {"kind": "working", "started_at": self.run.started_at}
            if isinstance(self.run, Timer)
            else {"kind": self.run}
        )
        result: dict[str, object] = {
            "title": self.title,
            "pinned": self.pinned,
            "snoozed": self.status == "snoozed",
            "state": state,
        }
        if self.attention:
            result["attention"] = self.attention
        return result

    def persisted(self) -> dict[str, object]:
        """Keep the catalogue's outcome field. Timers belong to the live session."""
        data = vars(self).copy()
        del data["run"]
        data["outcome"] = self.outcome
        return data

    @classmethod
    def for_remote(cls, task_id: str, project: str) -> Task:
        return cls(task_id, "", project, str(Path.home()), terminal_command(project))

    @classmethod
    def restored(cls, raw: dict[str, Any]) -> Task:
        outcome = raw.get("outcome")
        values = {k: v for k, v in raw.items() if k in _TASK_FIELDS}
        return cls(**values, run=outcome if is_inactive(outcome) else "idle")

    @property
    def remote(self) -> Target | None:
        return remote_project(self.project)

    @property
    def is_home(self) -> bool:
        return not self.project and self.cwd == str(Path.home())

    @property
    def elapsed(self) -> str:
        return self.elapsed_at(time.monotonic())[0]

    def elapsed_at(self, now: float) -> tuple[str, float | None]:
        """Display text and the monotonic instant when it next changes."""
        if not isinstance(self.run, Timer):
            return "", None
        started = self.run.monotonic
        minutes, seconds = divmod(int(now - started), 60)
        if not minutes:
            return f"{seconds}s", started + seconds + 1
        next_change = started + (minutes + 1) * 60
        hours, minutes = divmod(minutes, 60)
        return (f"{hours}h {minutes}m" if hours else f"{minutes}m"), next_change

    @property
    def section(self) -> str:
        if self.status != "active":
            return self.status.capitalize()
        if self.pinned:
            return "Pinned"
        return "Working" if self.working and not self.attention else "Active"

    def update(self, action: str, value: str = "") -> None:
        if action == "title":
            if not value.strip():
                raise ValueError("A task needs a title")
            self.title = value.strip()[:160]
        elif action == "working":
            if not self.working:
                self.run = Timer(time.monotonic(), int(time.time()))
        elif is_inactive(action):
            self.run = action
        elif action == "attention":
            self.attention = value.strip()[:240] or "Needs attention"
            if self.status == "snoozed":
                self.status = "active"
        elif action == "ack":
            self.attention = ""
        elif action == "pin":
            self.pinned = not self.pinned
        elif action == "snooze":
            self.status = "snoozed"
        elif action in ("wake", "activate"):
            self.status = "active"
            if action == "activate":
                self.attention = ""
        else:
            raise ValueError("Unknown action")


@dataclass(frozen=True)
class Launch:
    """One controller launch, independent of the originating window tree."""

    origin: str
    title: str
    project: str
    cwd: str
    command: list[str]
    saved: float = field(default_factory=time.time)
    branch: str = ""
    frontend: bool = False

    @classmethod
    def from_task(
        cls,
        task: Task,
        cwd: str = "",
        title: str = "",
        command: list[str] | None = None,
        *,
        branch: str = "",
        frontend: bool = False,
    ) -> Launch:
        # History records the program and directory on the computer where
        # they run. The local Kitty wrapper belongs only to a live task.
        remote = task.remote
        return cls(
            task.id,
            title.strip()[:160] or task.title,
            task.project,
            cwd or (remote.path if remote else task.cwd),
            list(command or ([] if remote else task.command)),
            branch=branch,
            frontend=frontend,
        )

    @cached_property
    def search_name(self) -> str:
        return f"{self.title} {Path(self.project).name} {self.branch}".casefold()

    @cached_property
    def search_locations(self) -> str:
        # Only immutable fields belong here. SSH aliases can resolve mid-search.
        locations = short_path(self.cwd)
        if self.project and self.project != self.cwd:
            locations += " " + short_path(self.project)
        if remote := remote_project(self.project):
            locations += " " + remote.path
        return locations.casefold()

    def persisted(self) -> dict[str, object]:
        # Exclude derived search fields. The synchronous encoder only reads argv.
        return {name: getattr(self, name) for name in _LAUNCH_FIELDS}

    @classmethod
    def restored(cls, raw: dict[str, Any]) -> Launch:
        if not _LAUNCH_KEYS.issuperset(raw):
            raw = {k: v for k, v in raw.items() if k in _LAUNCH_KEYS}
        return cls(**raw)

    def recreate(self) -> Task:
        if self.project.startswith("ssh://"):
            # Fail closed on a corrupt saved address. Never treat its argv as local.
            target = Target.parse(self.project)
            cwd = self.cwd if self.cwd != target.path else ""
            if cwd and (not cwd.startswith("/") or not cwd.isprintable()):
                raise ValueError("Invalid remote directory")
            if self.frontend is True:
                if cwd or not self.command:
                    raise ValueError("Expected a local frontend for the saved SSH project")
                argv = self.command.copy()
            else:
                argv = terminal_command(self.project, cwd, self.command)
            return Task(uid(), self.title, self.project, str(Path.home()), argv)
        return Task(uid(), self.title, self.project, self.cwd, self.command.copy())


_TASK_FIELDS = frozenset(f.name for f in fields(Task) if f.name != "run")
_LAUNCH_FIELDS = tuple(f.name for f in fields(Launch))
_LAUNCH_KEYS = frozenset(_LAUNCH_FIELDS)
_encode = json.JSONEncoder(separators=(",", ":")).encode


class Catalogue:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or Path(os.getenv("XDG_STATE_HOME", Path.home() / ".local/state")) / "atowm"
        self.file = self.path / "tasks.json"
        data = json.loads(self.file.read_text()) if self.file.exists() else {}
        # Upgrade the old default and bundled OpenCode hook. Leave custom
        # controller commands alone, including terminal-specific options.
        for group in ("tasks", "history"):
            for entry in data.get(group, []):
                match entry.get("command"):
                    case ["foot"] | ["foot", "opencode", "--session", _]:
                        if not remote_project(entry["project"]):
                            entry["command"][0] = DEFAULT_TERMINAL
                    case [_, _, _, "atowm-ssh", _] as command if group == "history":
                        # Early SSH entries saved Kitty and its local working directory.
                        project = entry["project"]
                        if (remote := remote_project(project)) and command == terminal_command(project):
                            entry.update(command=[], cwd=remote.path)
        self.appearance: dict[str, bool] = data.get("appearance", {})
        self.projects: list[str] = data.get("projects", [])
        self.history = [Launch.restored(entry) for entry in data.get("history", [])]
        self._history_snapshot: list[tuple[Launch, list[str]]] = []
        self._history_json = "[]"
        self.tasks: list[Task] = []
        for raw in data.get("tasks", []):
            task = Task.restored(raw)
            if task.status == "settled":  # Migrate old catalogues without launching anything.
                self.history.append(Launch.from_task(task))
            else:
                self.tasks.append(task)

    def default_title(self, project: str, app: str) -> str:
        """Keep unnamed workspaces distinguishable under the same project label."""
        base = app.strip() or "Terminal"
        used = {t.title.casefold() for t in self.tasks if t.project == project}
        title = base
        number = 2
        while title.casefold() in used:
            title = f"{base} {number}"
            number += 1
        return title

    def remote_endpoints(self) -> set[Target]:
        """Only contact SSH destinations the user has opened in atowm."""
        projects = [*self.projects, *(t.project for t in self.tasks), *(h.project for h in self.history)]
        return {target.endpoint for uri in projects if (target := remote_project(uri))}

    def add_remote(self, task: Task) -> None:
        target = task.remote
        assert target
        task.title = self.default_title(task.project, target.folder)
        self.add(task, register=True)

    def new_home(self) -> Task:
        return Task(uid(), self.default_title("", "Home"), "", str(Path.home()), [DEFAULT_TERMINAL])

    def add_home(self, controller: str = "", command: list[str] | None = None) -> Task:
        task = self.new_home()
        if command:
            task.title = self.default_title("", controller)
            task.command = command.copy()
        self.add(task)
        return task

    def add(self, task: Task, *, register: bool = False) -> None:
        previous = self.projects
        if register and task.project:
            self.projects = [task.project, *(path for path in previous if path != task.project)]
        self.tasks.insert(0, task)
        try:
            self.save()
        except OSError:
            self.tasks.pop(0)
            self.projects = previous
            raise

    def update_task(self, task: Task, action: str, value: str = "", *, add: Task | None = None) -> bool:
        # Rows, controllers and windows share this object. Roll back in place.
        before = vars(task).copy()
        previous_outcome = task.outcome
        task.update(action, value)
        if action in RUN_ACTIONS and vars(task) == before:
            return False
        # A running clock is session-only. Persist only a change of outcome.
        if action not in RUN_ACTIONS or task.outcome != previous_outcome:
            try:
                if add is None:
                    self.save()
                else:
                    # Snoozing into a fresh workspace is one catalogue write.
                    self.add(add)
            except OSError:
                vars(task).update(before)
                raise
        return True

    def set_collapsed(self, collapsed: bool) -> None:
        previous = self.appearance
        self.appearance = {**previous, "collapsed": collapsed}
        try:
            self.save()
        except OSError:
            self.appearance = previous
            raise

    def remember(self, entry: Launch) -> None:
        previous = self.history
        self.history = [entry, *(e for e in previous if e.origin != entry.origin)]
        try:
            self.save()
        except OSError:
            self.history = previous
            raise

    def close(self, task: Task) -> None:
        if len(self.tasks) <= 1:
            raise ValueError(LAST_WORKSPACE)
        index = self.tasks.index(task)
        self.tasks.pop(index)
        try:
            self.save()
        except OSError:
            self.tasks.insert(index, task)
            raise

    def _encoded_history(self) -> str:
        # Launch is frozen, but its argv and the history list can change in place.
        if len(self.history) != len(self._history_snapshot) or any(
            entry is not old or entry.command != argv
            for entry, (old, argv) in zip(self.history, self._history_snapshot, strict=True)
        ):
            self._history_json = _encode([entry.persisted() for entry in self.history])
            self._history_snapshot = [(entry, entry.command.copy()) for entry in self.history]
        return self._history_json

    def save(self) -> None:
        data = (
            f'{{"projects":{_encode(self.projects)},'
            f'"history":{self._encoded_history()},'
            f'"appearance":{_encode(self.appearance)},'
            f'"tasks":{_encode([task.persisted() for task in self.tasks])}}}'
        )
        self.path.mkdir(exist_ok=True, parents=True, mode=0o700)
        pending = tempfile.NamedTemporaryFile(dir=self.path, mode="w", delete=False)
        try:
            with pending:
                pending.write(data)
                pending.flush()
                os.fsync(pending.fileno())
            os.replace(pending.name, self.file)
        except BaseException:
            Path(pending.name).unlink(missing_ok=True)
            raise
