"""JSON lines over a session-local socket. Only the UI thread touches the tree."""

from __future__ import annotations

import json
import secrets
import socketserver
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from atowm_common.protocol import MAX_REQUEST_BYTES, NotPlaced, OutcomeUnknown

from atowm.model import LAST_WORKSPACE, TASK_ACTIONS, App, Launch, Task, Tile, View
from atowm.scopes.protocol import EDITS, Request, parse_request

if TYPE_CHECKING:
    from atowm.scopes.desktop import Desktop
    from atowm.session.shell import Shell


@dataclass
class Grant:
    task: Task
    view: View
    tile: Tile
    app: App

    def resolve(self, req: Request) -> App:
        # Resolve a fresh subtree on every request, including after tabs close.
        self.view.root.find(self.tile.id)
        tile = self.tile.find(req.get("tile") or self.tile.id)
        target = req.get("app") or self.app.id
        for app in tile.apps():
            if app.id == target:
                return app
        raise ValueError("Application is outside this scope or has closed")


class Control:
    def __init__(self, path: Path, ui: Shell, dispatch: Callable[[Callable[[], bool]], object]) -> None:
        self.path, self.ui, self.dispatch = str(path), ui, dispatch
        self.grants: dict[str, Grant] = {}
        self.native: dict[str, Task] = {}
        self.owners: dict[str, str] = {}
        self.departed: dict[str, tuple[float, Task]] = {}

    def lock_path(self, task: Task) -> Path:
        return Path(self.path).with_name(f"{task.id}.lock")

    def lock(self, task: Task, token: str) -> None:
        # The GTK thread serializes claims and dispatch. Never put tokens on disk.
        owner = self.owners.get(task.id)
        if owner == token:
            return
        if owner is not None:
            raise ValueError("Another application controls this workspace")
        self.lock_path(task).touch(mode=0o600, exist_ok=False)
        self.owners[task.id] = token
        # An earlier controller's exit hook cannot overwrite its successor's history.
        self.departed = {k: v for k, v in self.departed.items() if v[1] is not task}

    def unlock(self, task: Task) -> None:
        self.ui.cancel_placements(task)
        self.lock_path(task).unlink(missing_ok=True)
        del self.owners[task.id]
        if task.working:
            self.ui.change(task, "stopped")

    def _issue(self, task: Task, controller: bool) -> dict[str, str]:
        token = secrets.token_urlsafe(32)
        if controller:
            self.lock(task, token)
        return dict(ATOWM_SOCKET=self.path, ATOWM_TOKEN=token, ATOWM_TASK=task.id, ATOWM_CWD=task.cwd)

    def grant_native(self, task: Task, *, controller: bool = False) -> dict[str, str]:
        env = self._issue(task, controller)
        self.native[env["ATOWM_TOKEN"]] = task
        return env

    def grant(
        self, task: Task, view: View, tile: Tile, app: App, *, controller: bool = False
    ) -> dict[str, str]:
        env = self._issue(task, controller)
        self.grants[env["ATOWM_TOKEN"]] = Grant(task, view, tile, app)
        return dict(env, ATOWM_TILE=tile.id, ATOWM_APP=app.id)

    def revoke(self, app: App) -> None:
        for token, grant in list(self.grants.items()):
            if grant.app is app:
                del self.grants[token]
                self.ended(grant.task, token)

    def ended(self, task: Task, token: str, *, launched: bool = True) -> None:
        self.native.pop(token, None)
        if self.owners.get(task.id) != token:
            return
        self.unlock(task)
        if not launched:
            return
        # Allow a terminal's HUP/EXIT trap to finish after its process is reaped.
        now = time.monotonic()
        self.departed = {k: v for k, v in self.departed.items() if v[0] > now}
        self.departed[token] = (now + 5, task)

    def forget(self, task: Task) -> None:
        for token, owner in list(self.native.items()):
            if owner is task:
                self.ended(task, token)

    def remember(self, task: Task, req: Request) -> None:
        cwd, title, argv = req.get("cwd", task.cwd), req.get("title", ""), req.get("command", [])
        if not Path(cwd).is_absolute():
            raise ValueError("A resume directory must be an absolute path")
        branch = self.ui.activity.worktrees.branches.get(cwd, "")
        self.ui.catalogue.remember(Launch.from_task(task, cwd, title, argv, branch=branch))
        self.ui.history_changed()

    def prepare(self, req: Request) -> tuple[object, Desktop | None]:
        token = req.get("token", "")
        op = req["op"]
        task = self.native.get(token)
        grant = self.grants.get(token)
        if task is None:
            if grant is None:
                late = self.departed.get(token)
                if op in ("remember", "unlock") and late and late[0] > time.monotonic():
                    if op == "remember":
                        self.remember(late[1], req)
                    self.departed.pop(token)
                    return None, None
                raise ValueError("Invalid or expired scope")
            task = grant.task
            grant.view.root.find(grant.tile.id)
        if op == "lock":
            self.lock(task, token)
            return None, None
        if self.owners.get(task.id) != token:
            raise ValueError("Controller lock required. Run atowmctl lock")
        if op == "unlock":
            self.unlock(task)
            return None, None
        if op in TASK_ACTIONS:
            if op == "close" and grant and grant.tile is not grant.view.root:
                raise ValueError("This operation requires workspace control")
            if op == "remember":
                self.remember(task, req)
                return None, None
            if op == "close":
                if not self.ui.close_workspace(task):
                    raise ValueError(LAST_WORKSPACE)
                return None, None
            self.ui.change(task, op, req.get("value", ""))
            return task.section, None
        if grant is None:
            return self.ui.native_request(task, req), None
        if "anchor" in req or op in EDITS:
            raise ValueError("This operation requires native workspace control")
        scope = grant.tile
        if op == "tree":
            return scope.describe(), None
        if op in ("tab", "split"):
            tile = scope.find(req.get("tile") or scope.id)
            axis = req.get("axis") if op == "split" else None
            return self.ui.launch(task, tile, req["command"], axis, background=True), None
        app = grant.resolve(req)
        return None, self.ui.desktops[app.id]

    def handle(self, req: Request) -> object:
        future: Future[tuple[object, Desktop | None]] = Future()

        def prepare() -> bool:
            if not future.set_running_or_notify_cancel():
                return False
            try:
                future.set_result(self.prepare(req))
            except Exception as e:
                future.set_exception(e)
            return False

        self.dispatch(prepare)
        try:
            result, desktop = future.result(timeout=30)
        except TimeoutError:
            # A stalled GTK loop must not execute a queued close after the caller gave up.
            if future.cancel():
                raise ValueError("Broker timed out before dispatch") from None
            raise OutcomeUnknown("Request still running. Inspect state before retrying.") from None
        if isinstance(result, Future):
            # Only this connection waits for the client to map. GTK must keep
            # dispatching window events, close requests and lock handoffs.
            try:
                return result.result(timeout=25)
            except TimeoutError:
                raise OutcomeUnknown(
                    "Placement reply timed out. Inspect windows before retrying."
                ) from None
        return desktop.operate(req) if desktop else result

    def start(self) -> None:
        class Handler(socketserver.StreamRequestHandler):
            def handle(handler) -> None:
                handler.connection.settimeout(30)
                try:
                    line = handler.rfile.readline(MAX_REQUEST_BYTES + 1)
                    if len(line) > MAX_REQUEST_BYTES:
                        raise ValueError("Request too large")
                    reply = {"result": self.handle(parse_request(json.loads(line)))}
                except OutcomeUnknown as e:
                    reply = {"error": str(e), "outcome": "unknown"}
                except NotPlaced as e:
                    reply = {"error": str(e), "outcome": "not_placed"}
                except Exception as e:
                    reply = {"error": str(e)}
                try:
                    handler.wfile.write(json.dumps(reply).encode() + b"\n")
                except (ConnectionError, TimeoutError):
                    pass

        class Server(socketserver.ThreadingUnixStreamServer):
            daemon_threads = True

        self.server = Server(self.path, Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
