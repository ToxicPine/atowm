"""Let the controller resolve close prompts before handing off to the shell."""

from __future__ import annotations

import logging
import secrets
import subprocess
from concurrent.futures import Future
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict, cast

from atowm_common.protocol import OutcomeUnknown

from atowm.model import Task
from atowm.scopes.native import selector
from atowm.session import sway
from atowm.session.closing import Closing
from atowm.ui.bindings import GLib

if TYPE_CHECKING:
    from atowm.scopes.protocol import Request
    from atowm.session.shell import Shell


REMAINING = "Windows or launches remain. Check atowm close status"


class Status(TypedDict):
    state: str
    ready: bool
    remaining: list[dict[str, object]]
    pending: list[dict[str, object]]


class Cooperative:
    """One reservation while the current owner resolves prompts and exits."""

    def __init__(self, ui: Shell, task: Task, host: subprocess.Popen[bytes]) -> None:
        self.ui, self.task, self.host = ui, task, host
        self.close_id = secrets.randbelow(2**63 - 1) + 1
        self.unasked: set[int] | None = None
        self.armed = False
        self.waiters: dict[Future[object], tuple[Status | None, int]] = {}
        self.forcing: Future[object] | None = None

    def peers(self, tree: sway.Node) -> list[sway.Node]:
        windows = sway.windows(sway.subtree(self.task, tree))
        # The grant belongs to the original launch, usually Kitty, not the
        # transient CLI process. Never guess a controller from title or focus.
        hosts = [w for w in sway.windows(tree) if w["pid"] == self.host.pid]
        if self.host.returncode is not None or len(hosts) != 1 or hosts[0] not in windows:
            raise ValueError("Expected one controller window in this workspace")
        return [w for w in windows if w["pid"] != self.host.pid]

    def pending(self) -> list[subprocess.Popen[bytes]]:
        processes = [p for t, _, p in self.ui.pending.values() if t is self.task]
        processes.extend(p.process for p in self.ui.placements if p.task is self.task)
        return sorted(processes, key=lambda p: p.pid)

    def snapshot(self) -> Status:
        active = self.ui.closing.get(self.task.id) is self
        peers = self.peers(sway.query("get_tree"))
        pending = self.pending()
        state = "armed" if self.armed else "closing"
        return Status(
            state=state if active else "open",
            ready=active and not peers and not pending,
            remaining=[
                dict(
                    id=w["id"],
                    app=w.get("app_id") or "",
                    title=w.get("name") or "",
                    close_requested=active and w.get("atowm_close_id") == self.close_id,
                )
                for w in peers
            ],
            pending=[dict(pid=p.pid, app=Path(cast(list[str], p.args)[0]).name) for p in pending],
        )

    def request(self, ident: int) -> None:
        try:
            sway.edit(f"{selector(self.task, ident)} atowm_close request {self.close_id}")
        except OutcomeUnknown:
            # The request may already have reached the client. Never replay it.
            if self.unasked is not None:
                self.unasked.discard(ident)
            raise
        if self.unasked is not None:
            self.unasked.discard(ident)
        self.changed()

    def begin(self) -> None:
        if self.armed or self.unasked == set():
            return
        if not self.ui.can_close(self.task):
            raise ValueError(self.ui.keys.last_workspace())
        peers = self.peers(sway.query("get_tree"))
        # A retry can only address the original windows still in scope.
        # A new save dialog must never become a target during this pass.
        ids = {w["id"] for w in peers}
        if self.unasked is None:
            self.unasked = ids
        else:
            self.unasked.intersection_update(ids)
        self.ui.closing[self.task.id] = self
        rejected = None
        for node in peers:
            ident = node["id"]
            if ident not in self.unasked:
                continue
            try:
                self.request(ident)
            except OutcomeUnknown:
                raise
            except ValueError as error:
                if any(w["id"] == ident for w in sway.windows(sway.subtree(self.task))):
                    rejected = error
                else:
                    self.unasked.discard(ident)
        if rejected:
            raise rejected

    def force(self) -> None:
        peers = self.peers(sway.query("get_tree"))
        viewers = {p.pid for _, p in self.ui.viewers.values()}
        if any(w["pid"] in viewers for w in peers):
            raise ValueError("Resolve remote windows before forcing a close")
        # Direct force may fail partway. Keep its original targets so an
        # intervening explicit close and its dialog are safe on later begin.
        if self.unasked is None:
            self.unasked = {w["id"] for w in peers}
        self.ui.closing[self.task.id] = self
        for node in peers:
            ident = node["id"]
            try:
                sway.edit(f"{selector(self.task, ident)} atowm_close force")
            except OutcomeUnknown:
                raise
            except ValueError:
                # A single disconnect can remove several windows.
                if any(w["id"] == ident for w in sway.windows(sway.subtree(self.task))):
                    raise
        if self.ui.launching(self.task):
            # A launch may already have mapped while its new event is queued.
            mapped = {w["pid"] for w in sway.windows(sway.query("get_tree"))}
            for task, _, process in self.ui.pending.values():
                if (
                    task is self.task
                    and process is not self.host
                    and process.pid not in mapped | viewers
                ):
                    process.terminate()
            for placement in self.ui.placements:
                if placement.task is self.task and placement.process is not self.host:
                    placement.cancel()

    def status(self, wait: int) -> Status | Future[object]:
        current = self.snapshot()
        if not wait or current["ready"] or current["state"] == "open":
            return current
        return self.wait(wait, current)

    def finish(self, force: bool) -> Future[object] | None:
        if not self.ui.can_close(self.task):
            raise ValueError(self.ui.keys.last_workspace())
        if force:
            if self.forcing:
                return self.forcing
            if self.armed and self.snapshot()["ready"]:
                return None
            # An explicit force may target windows that appeared after finish.
            self.armed = False
            self.force()
        if self.snapshot()["ready"]:
            self.armed = True
            self.changed()
            return None
        if force:
            # Termination and placement cancellation complete asynchronously.
            # Never repeat the destructive pass, even when more windows arrive.
            self.forcing = self.wait(3, None)
            return self.forcing
        raise ValueError(REMAINING)

    def wait(self, seconds: int, previous: Status | None) -> Future[object]:
        # GTK serializes the initial read and registration with event delivery.
        reply: Future[object] = Future()

        def expired() -> bool:
            self.changed(expired=reply)
            return GLib.SOURCE_REMOVE

        self.waiters[reply] = previous, GLib.timeout_add(seconds * 1000, expired)
        return reply

    def changed(self, *, expired: Future[object] | None = None) -> None:
        if not self.waiters:
            return
        try:
            current = self.snapshot()
        except Exception as error:
            self.fail_waiters(error)
            return
        # Publish the transition before completing any waiter, regardless of
        # whether status or force registered first.
        if self.forcing and current["ready"] and self.ui.can_close(self.task):
            self.armed = True
            current["state"] = "armed"
        for reply, (previous, timer) in list(self.waiters.items()):
            if reply is not expired:
                if previous == current or (previous is None and not current["ready"]):
                    continue
                GLib.source_remove(timer)
            del self.waiters[reply]
            if previous is not None:
                reply.set_result(current)
            elif current["ready"] and self.armed:
                self.forcing = None
                reply.set_result(None)
            else:
                self.forcing = None
                reply.set_exception(ValueError(REMAINING))

    def fail_waiters(self, error: Exception) -> None:
        for reply, (_, timer) in self.waiters.items():
            GLib.source_remove(timer)
            reply.set_exception(error)
        self.waiters.clear()
        self.forcing = None

    def stop(self) -> None:
        self.fail_waiters(ValueError("Workspace close cancelled"))
        try:
            sway.command(f"atowm_close clear {self.close_id}")
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            # IPC failure must not strand the reservation or its owner lock.
            logging.warning("Could not clear close requests: %s", error)

    def release(self, *, exited: bool = False) -> None:
        del self.ui.closing[self.task.id]
        if not exited and self.waiters:
            self.changed()
        self.stop()
        if exited and self.armed:
            # A terminal can be reaped just before its Wayland window unmaps.
            # Wait for emptiness without issuing any further requests.
            job = self.ui.closing[self.task.id] = Closing(self.ui, self.task, requested=True)
            job.changed()


def coordinate(ui: Shell, task: Task, req: Request) -> object:
    action = req.get("action")
    job = ui.closing.get(task.id)
    if isinstance(job, Closing):
        raise ValueError("Workspace is already closing")
    if action == "cancel":
        if job:
            job.release()
        return None
    if job is None:
        host = ui.hosts.get(req["token"])
        if host is None:
            raise ValueError("Cannot identify the controller launch")
        job = Cooperative(ui, task, host)
        if action == "finish":
            raise ValueError("Run atowm close begin first")
    if action == "begin":
        return job.begin()
    if action == "status":
        return job.status(req.get("wait", 0))
    return job.finish(req.get("force", False))
