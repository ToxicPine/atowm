"""Tell Sway which workspace launched each window, and what to call it.

Sway shows that name while the window is in another workspace. It never affects
control, which follows the workspace a window is in now.
"""

from __future__ import annotations

import logging
import os
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple
from urllib.parse import quote

from atowm_viewer import Target

from atowm.model import Task
from atowm.projects import short_path
from atowm.session import sway
from atowm.ui.bindings import GLib

if TYPE_CHECKING:
    from atowm.session.shell import Shell

# Keep nothing else from a process, least of all its controller token.
VARIABLES = ("ATOWM_TASK", "ATOWM_CWD", "ATOWM_SSH_DESTINATION", "ATOWM_SSH_PORT", "ATOWM_REMOTE_PATH")


@dataclass(frozen=True)
class Origin:
    """The workspace as it was at launch. It can have closed since."""

    task: str
    cwd: str
    remote: Target | None
    desktop: str  # Its Sway workspace.

    @classmethod
    def of_process(cls, pid: int) -> Origin | None:
        try:
            entries = os.fsdecode(Path(f"/proc/{pid}/environ").read_bytes()).split("\0")
            variables = {
                name: value
                for name, _, value in (e.partition("=") for e in entries)
                if name in VARIABLES
            }
            task = variables["ATOWM_TASK"]
            # Any process can set these, so check whatever a Sway command will contain.
            desktop = sway.workspace_name(task)
            return cls(task, variables["ATOWM_CWD"], Target.from_environment(variables), desktop)
        except (OSError, ValueError, KeyError):
            # Another user's process, or an app that some service started.
            return None


class Visitor(NamedTuple):
    window: sway.Node
    origin: Origin
    host: str  # The Sway workspace showing it.


class Origins:
    def __init__(self, ui: Shell) -> None:
        self.ui = ui
        self.known: dict[int, Origin | None] = {}
        self.names: list[tuple[str, str, str]] = []
        self.folders: set[str] = set()  # Local checkouts of closed workspaces still on show.
        self.pending = 0

    def of(self, window: sway.Node) -> Origin | None:
        # A process keeps the environment it started with.
        ident = window["id"]
        if ident not in self.known:
            self.known[ident] = Origin.of_process(window["pid"])
        return self.known[ident]

    def visitors(self, root: sway.Node) -> Iterator[Visitor]:
        for desktop in sway.nodes(root):
            if desktop.get("type") == "workspace":
                for window in sway.windows(desktop):
                    origin = self.of(window)
                    if origin and desktop["name"] != origin.desktop:
                        yield Visitor(window, origin, desktop["name"])

    def workspace(self, origin: Origin) -> Task | None:
        return next((t for t in self.ui.catalogue.tasks if t.id == origin.task), None)

    def label(self, origin: Origin) -> str:
        task = self.workspace(origin)
        if task is None:
            folder = short_path(origin.cwd)
            if remote := origin.remote:
                folder = f"{self.ui.ssh.name(remote)}:{remote.path or '~'}"
            return folder
        shared = Counter(t.title.casefold() for t in self.ui.catalogue.tasks)[task.title.casefold()] > 1
        return f"{task.project_name} / {task.title}" if shared else task.title

    def renamed(self) -> None:
        names = [(t.id, t.title, t.project) for t in self.ui.catalogue.tasks]
        if names != self.names:
            self.names = names
            self.changed()

    def changed(self) -> None:
        # Opening a workspace maps several windows at once. One look covers them.
        if not self.pending:
            self.pending = GLib.idle_add(self.refresh)

    def refresh(self) -> bool:
        self.pending = 0
        try:
            origins = {w["id"]: self.of(w) for w in sway.windows(sway.query("get_tree"))}
            self.known = origins  # Forget closed windows.
            commands = []
            self.folders = set()
            for ident, origin in origins.items():
                if origin is None:
                    continue
                state = "open" if self.workspace(origin) else "closed"
                if state == "closed" and not origin.remote:
                    self.folders.add(origin.cwd)
                name = quote(" ".join(self.label(origin).split()), safe="")
                commands.append(f"[con_id={ident}] atowm_origin {state} {origin.desktop} {name}")
            self.ui.watch_worktrees()
            if commands:
                sway.command("; ".join(commands))
        except (OSError, ValueError) as error:
            # A window can close in between, and stock Sway has no such tag.
            logging.info("Could not label every window: %s", error)
        return GLib.SOURCE_REMOVE

    def stop(self) -> None:
        if self.pending:
            GLib.source_remove(self.pending)
            self.pending = 0
