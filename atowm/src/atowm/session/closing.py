"""Close just the requested Sway workspace."""

from __future__ import annotations

import subprocess
import time
from typing import TYPE_CHECKING

from atowm.model import Task
from atowm.session import sway
from atowm.ui.bindings import GLib

if TYPE_CHECKING:
    from atowm.session.shell import Shell


class Closing:
    def __init__(self, ui: Shell, task: Task, *, requested: bool = False) -> None:
        self.ui, self.task = ui, task
        self.requested = requested
        self.waiting = False
        self.deadline = time.monotonic() + 10
        self.timer = 0

    def start(self) -> None:
        task = self.task
        # Cancel launches that have not yet mapped a window. A late mapping
        # must never be routed back into a removed workspace.
        self.ui.cancel_placements(task)
        for owner, _, process in list(self.ui.pending.values()):
            if owner is task:
                process.terminate()
        self.changed()

    def changed(self) -> None:
        # Collapse a burst of close/move events. Once a close was requested,
        # only another event or the final deadline warrants a fresh tree.
        if self.timer and not self.waiting:
            return
        self.stop()
        self.waiting = False
        self.timer = GLib.timeout_add(120, self.check)

    def stop(self) -> None:
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0

    def check(self) -> bool:
        self.timer = 0
        task = self.task
        try:
            windows = sway.windows(sway.subtree(task))
            if not self.requested:
                # Take one snapshot. Never send a second close to a save dialog
                # or to an unrelated window moved here while a client is deciding.
                self.requested = True
                scope = f' workspace="^{sway.workspace(task)}$"'
                for node in windows:
                    try:
                        sway.command(f"[con_id={node['id']}{scope}] kill")
                    except ValueError:
                        # A client can exit between get_tree and the close request.
                        continue
            pending = self.ui.launching(task)
            if windows or pending:
                remaining = self.deadline - time.monotonic()
                if remaining > 0:
                    self.waiting = True
                    self.timer = GLib.timeout_add(int(remaining * 1000) + 1, self.check)
                    return GLib.SOURCE_REMOVE
                raise ValueError("Some windows are still open. Finish saving and try closing again.")
            if target := self.ui.replacement(task):
                sway.switch(target)
            # A client may have mapped during output selection or switching.
            if sway.windows(sway.subtree(task)) or self.ui.launching(task):
                raise ValueError("A window opened while closing. Review the workspace and try again.")
            self.ui.control.forget(task)
            self.ui.catalogue.close(task)
            self.ui.notifications.acknowledge(task)
            self.ui.sync(force=True)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            self.ui.notifications.error("Could not close workspace", str(exc))
        self.ui.closing.pop(task.id, None)
        return GLib.SOURCE_REMOVE
