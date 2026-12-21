"""The durable task catalogue and the live, recursive layout are independent."""

from __future__ import annotations

import json
import os
import secrets
import tempfile
import time
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path

from atowm_common.protocol import RUN_ACTIONS

TASK_ACTIONS = (*RUN_ACTIONS, "attention", "ack", "title", "remember", "close")
SECTIONS = ("Pinned", "Active", "Working", "Snoozed")
DEFAULT_TERMINAL = "kitty"
LAST_WORKSPACE = "Create another workspace first with Super+N or Super+Shift+N."


def uid() -> str:
    return secrets.token_hex(6)


@dataclass
class Task:
    id: str
    title: str
    project: str
    cwd: str
    command: list[str]
    status: str = "active"
    pinned: bool = False
    working: bool = False
    attention: str = ""
    agent: bool = False
    outcome: str = ""
    started: float | None = None

    @property
    def is_home(self) -> bool:
        return not self.project and not self.agent and self.cwd == str(Path.home())

    @property
    def elapsed(self) -> str:
        return self.elapsed_at(time.monotonic())[0]

    def elapsed_at(self, now: float) -> tuple[str, float | None]:
        """Display text and the monotonic instant when it next changes."""
        if self.started is None:
            return "", None
        minutes, seconds = divmod(int(now - self.started), 60)
        if not minutes:
            return f"{seconds}s", self.started + seconds + 1
        next_change = self.started + (minutes + 1) * 60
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
                self.started = time.monotonic()
            self.working, self.outcome = True, ""
        elif action in RUN_ACTIONS:
            self.working, self.started = False, None
            self.outcome = "" if action == "idle" else action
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
    agent: bool
    saved: float = field(default_factory=time.time)
    branch: str = ""

    @classmethod
    def from_task(
        cls,
        task: Task,
        cwd: str = "",
        title: str = "",
        command: list[str] | None = None,
        *,
        branch: str = "",
    ) -> Launch:
        return cls(
            task.id,
            title.strip()[:160] or task.title,
            task.project,
            cwd or task.cwd,
            list(command or task.command),
            task.agent,
            branch=branch,
        )

    def recreate(self) -> Task:
        return Task(uid(), self.title, self.project, self.cwd, self.command.copy(), agent=self.agent)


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
                        entry["command"][0] = DEFAULT_TERMINAL
        self.appearance: dict[str, bool] = data.get("appearance", {})
        self.projects: list[str] = data.get("projects", [])
        self.history: list[Launch] = [Launch(**entry) for entry in data.get("history", [])]
        self.tasks: list[Task] = []
        for raw in data.get("tasks", []):
            task = Task(**raw)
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

    def new_home(self) -> Task:
        return Task(uid(), self.default_title("", "Home"), "", str(Path.home()), [DEFAULT_TERMINAL])

    def add_home(self) -> Task:
        task = self.new_home()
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
        task.update(action, value)
        if action in RUN_ACTIONS and vars(task) == before:
            return False
        # A running clock is session-only. Persist only a change of outcome.
        if action not in RUN_ACTIONS or task.outcome != before["outcome"]:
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

    def save(self) -> None:
        # Execution state belongs to the running controller, never a previous login.
        data = {
            "projects": self.projects,
            "history": [asdict(e) for e in self.history],
            "appearance": self.appearance,
            "tasks": [dict(asdict(t), working=False, started=None) for t in self.tasks],
        }
        self.path.mkdir(exist_ok=True, parents=True, mode=0o700)
        pending = tempfile.NamedTemporaryFile(dir=self.path, mode="w", delete=False)
        try:
            with pending:
                json.dump(data, pending, indent=2)
                pending.flush()
                os.fsync(pending.fileno())
            os.replace(pending.name, self.file)
        except BaseException:
            Path(pending.name).unlink(missing_ok=True)
            raise


@dataclass
class App:
    command: list[str]
    id: str = field(default_factory=uid)

    @property
    def label(self) -> str:
        return Path(self.command[0]).name


@dataclass
class Split:
    axis: str
    left: "Tile"
    right: "Tile"
    ratio: float = 0.5
    id: str = field(default_factory=uid)

    @property
    def label(self) -> str:
        return " + ".join(
            child.current.label if child.current else "…" for child in (self.left, self.right)
        )


@dataclass
class Tile:
    tabs: list[App | Split] = field(default_factory=list)
    selected: int = 0
    id: str = field(default_factory=uid)

    @property
    def current(self) -> App | Split | None:
        return self.tabs[self.selected] if self.tabs else None

    def tiles(self) -> Iterator[Tile]:
        yield self
        for tab in self.tabs:
            if isinstance(tab, Split):
                yield from tab.left.tiles()
                yield from tab.right.tiles()

    def apps(self) -> Iterator[App]:
        return (tab for t in self.tiles() for tab in t.tabs if isinstance(tab, App))

    def find(self, tile_id: str) -> Tile:
        for tile in self.tiles():
            if tile.id == tile_id:
                return tile
        raise ValueError("Tile is outside this scope or has closed")

    def add(self, app: App, axis: str | None = None) -> Tile:
        if axis and self.tabs:
            child = Tile([app])
            self.tabs[self.selected] = Split(axis, Tile([self.tabs[self.selected]]), child)
            return child
        self.tabs.append(app)
        self.selected = len(self.tabs) - 1
        return self

    def remove(self, index: int) -> list[App]:
        tab = self.tabs.pop(index)
        self.selected = max(0, min(self.selected - (index < self.selected), len(self.tabs) - 1))
        return [tab] if isinstance(tab, App) else [*tab.left.apps(), *tab.right.apps()]

    def describe(self) -> dict[str, object]:
        def describe_tab(tab: App | Split) -> dict[str, object]:
            if isinstance(tab, App):
                return {"app": tab.id, "name": tab.label}
            return {"split": tab.axis, "children": [tab.left.describe(), tab.right.describe()]}

        return {"tile": self.id, "selected": self.selected, "tabs": list(map(describe_tab, self.tabs))}


class View:
    """A zoom changes only the root being rendered, never the underlying tree."""

    def __init__(self) -> None:
        self.root = Tile()
        self.stack = [self.root]
        self.focus = self.root

    @property
    def visible(self) -> Tile:
        return self.stack[-1]

    def tab_group(self) -> Tile | None:
        """Follow only selected splits, stopping at the current zoom boundary."""

        def path(tile: Tile) -> list[Tile]:
            if tile is self.focus:
                return [tile]
            tab = tile.current
            if isinstance(tab, Split):
                branch = path(tab.left) or path(tab.right)
                if branch:
                    return [tile, *branch]
            return []

        return next((t for t in reversed(path(self.visible)) if len(t.tabs) > 1), None)

    def expand(self, tile: Tile) -> None:
        self.visible.find(tile.id)
        if self.visible is not tile:
            self.stack.append(tile)
        self.focus = tile

    def back(self) -> None:
        if len(self.stack) > 1:
            self.stack.pop()
        self.focus = self.visible
