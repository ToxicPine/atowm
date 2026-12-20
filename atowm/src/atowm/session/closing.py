"""Close just the requested Sway workspace and its independent displays."""

from __future__ import annotations

import os
import subprocess
import time
from concurrent.futures import Future
from typing import TYPE_CHECKING

from atowm.model import Task
from atowm.session import sway
from atowm.ui.bindings import GLib

if TYPE_CHECKING:
    from atowm.session.shell import Shell


def focused() -> sway.Node:
    return next(w for w in sway.query("get_workspaces") if w["focused"])


class Closing:
    def __init__(self, ui: Shell, task: Task | None, plain_id: int | None = None) -> None:
        self.ui, self.task, self.plain_id = ui, task, plain_id
        self.stopping: list[Future[None]] = []
        self.requested = False
        self.deadline = time.monotonic() + 10
        self.timer = 0

    def start(self) -> None:
        if self.task:
            task = self.task
            if panel := self.ui.agents.get(task.id):
                self.stopping = panel.dispose()
                panel.window.destroy()
            # Cancel launches that have not yet mapped a window. A late mapping
            # must never be routed back into a removed workspace.
            self.ui.cancel_placements(task)
            for owner, _, process in list(self.ui.pending.values()):
                if owner is task:
                    process.terminate()
        self.timer = GLib.timeout_add(120, self.check)

    def check(self) -> bool:
        task = self.task
        try:
            if task:
                root = sway.subtree(task)
            else:
                root = next(
                    (n for n in sway.nodes(sway.query("get_tree")) if n["id"] == self.plain_id),
                    sway.Node(),
                )
            windows = sway.windows(root)
            if not self.requested:
                # Take one snapshot. Never send a second close to a save dialog
                # or to an unrelated window moved here while a client is deciding.
                self.requested = True
                scope = f' workspace="^{sway.workspace(task)}$"' if task else ""
                for node in windows:
                    if node["pid"] == os.getpid():
                        continue
                    try:
                        sway.command(f"[con_id={node['id']}{scope}] kill")
                    except ValueError:
                        # A client can exit between get_tree and the close request.
                        continue
            pending = task and self.ui.launching(task)
            if windows or pending or not all(f.done() for f in self.stopping):
                if time.monotonic() < self.deadline:
                    return GLib.SOURCE_CONTINUE
                raise ValueError("Some windows are still open. Finish saving and try closing again.")
            for future in self.stopping:
                future.result()
            if root and focused()["id"] == root["id"]:
                sway.command("workspace --no-auto-back-and-forth 1")
            if task:
                self.ui.control.forget(task)
                self.ui.catalogue.close(
                    task, branch=self.ui.activity.worktrees.branches.get(task.cwd, "")
                )
                self.ui.notifications.acknowledge(task)
                self.ui.history_changed()
                self.ui.sync(force=True)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            self.ui.notifications.error("Could not close workspace", str(exc))
        self.ui.closing.pop(task.id if task else "", None)
        return GLib.SOURCE_REMOVE
