"""Let the controller resolve close prompts before handing off to the shell."""

from __future__ import annotations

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
                    close_requested=w.get("atowm_close_requested", False),
                )
                for w in peers
            ],
            pending=[dict(pid=p.pid, app=Path(cast(list[str], p.args)[0]).name) for p in pending],
        )

    def request_windows(self, *, force: bool) -> None:
        # Only this snapshot gets requests. A late dialog or a window moved
        # here while saving must remain available for the controller.
        tree = sway.query("get_tree")
        peers = self.peers(tree)
        viewers = {p.pid for _, p in self.ui.viewers.values()}
        if force and any(w["pid"] in viewers for w in peers):
            raise ValueError("Resolve remote windows before forcing a close")
        self.ui.closing[self.task.id] = self
        command = "atowm_close force" if force else "atowm_close"
        for node in peers:
            if not force and node.get("atowm_close_requested"):
                continue
            ident = node["id"]
            try:
                sway.edit(f"{selector(self.task, ident)} {command}")
            except OutcomeUnknown:
                # Never replay an ambiguous request.
                raise
            except ValueError:
                # A single disconnect can remove several windows.
                if any(w["id"] == ident for w in sway.windows(sway.subtree(self.task))):
                    raise
        if force and self.ui.launching(self.task):
            # A launch may already have mapped while its new event is queued.
            mapped = {w["pid"] for w in sway.windows(sway.query("get_tree"))}
            for task, _, process in self.ui.pending.values():
                if task is self.task and process is not self.host and process.pid not in mapped | viewers:
                    process.terminate()
            for placement in self.ui.placements:
                if placement.task is self.task and placement.process is not self.host:
                    placement.cancel()

    def status(self, wait: int) -> Status | Future[object]:
        current = self.snapshot()
        if not wait or current["ready"] or current["state"] != "closing":
            return current
        return self.wait(wait, current)

    def finish(self, force: bool) -> Future[object] | None:
        if not self.ui.can_close(self.task):
            raise ValueError(self.ui.keys.last_workspace())
        if force and not self.armed:
            if self.forcing:
                return self.forcing
            self.request_windows(force=True)
        if self.snapshot()["ready"]:
            self.armed = True
            self.changed()
            return None
        if force and not self.armed:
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
            self.stop(error)
            return
        for reply, (previous, timer) in list(self.waiters.items()):
            if reply is not expired:
                if previous == current or (previous is None and not current["ready"]):
                    continue
                GLib.source_remove(timer)
            del self.waiters[reply]
            if previous is not None:
                reply.set_result(current)
            elif current["ready"] and self.ui.can_close(self.task):
                self.armed = True
                self.forcing = None
                reply.set_result(None)
            else:
                self.forcing = None
                reply.set_exception(ValueError(REMAINING))

    def stop(self, error: Exception | None = None) -> None:
        for reply, (_, timer) in self.waiters.items():
            GLib.source_remove(timer)
            reply.set_exception(error or ValueError("Workspace close cancelled"))
        self.waiters.clear()
        self.forcing = None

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
        if action == "status":
            return job.snapshot()
        if action == "finish":
            raise ValueError("Run atowm close begin first")
        if action == "begin":
            if not ui.can_close(task):
                raise ValueError(ui.keys.last_workspace())
            job.request_windows(force=False)
            return None
    elif action == "begin":
        return None
    elif action == "status":
        return job.status(req.get("wait", 0))
    return job.finish(req.get("force", False))
