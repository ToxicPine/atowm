"""JSON lines over a session-local socket. Only the UI thread changes workspace state."""

from __future__ import annotations

import json
import secrets
import select
import socket
import socketserver
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from typing import TYPE_CHECKING

from atowm_common.protocol import MAX_REQUEST_BYTES, NotPlaced, OutcomeUnknown

from atowm.codex.client import SignedOut
from atowm.environment import HOME
from atowm.model import TASK_ACTIONS, Launch, Task
from atowm.scopes.protocol import Request, parse_request

if TYPE_CHECKING:
    from atowm.session.shell import Shell


class Control:
    def __init__(self, path: Path, ui: Shell, dispatch: Callable[[Callable[[], bool]], object]) -> None:
        self.path, self.ui, self.dispatch = str(path), ui, dispatch
        self.grants: dict[str, Task] = {}
        self.action_grants: set[str] = set()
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
        # A fresh claim supersedes an armed close left by an exit hook.
        self.ui.cancel_close(task)
        self.owners[task.id] = token
        self.ui.controllers_changed()
        # An earlier controller's exit hook cannot overwrite its successor's history.
        self.departed = {k: v for k, v in self.departed.items() if v[1] is not task}

    def unlock(self, task: Task) -> None:
        self.ui.cancel_close(task, unlocking=True)
        self.ui.cancel_placements(task, self.owners[task.id])
        self.lock_path(task).unlink(missing_ok=True)
        del self.owners[task.id]
        self.ui.controllers_changed()
        if task.working:
            self.ui.change(task, "stopped")

    def grant(self, task: Task, *, take_action: bool = False) -> dict[str, str]:
        token = secrets.token_urlsafe(32)
        self.grants[token] = task
        if take_action:
            self.action_grants.add(token)
        return dict(ATOWM_SOCKET=self.path, ATOWM_TOKEN=token, ATOWM_TASK=task.id, ATOWM_CWD=task.cwd)

    def ended(self, task: Task, token: str) -> None:
        self.grants.pop(token, None)
        self.action_grants.discard(token)
        if self.owners.get(task.id) != token:
            return
        self.unlock(task)
        # Allow a terminal's HUP/EXIT trap to finish after its process is reaped.
        now = time.monotonic()
        self.departed = {k: v for k, v in self.departed.items() if v[0] > now}
        self.departed[token] = (now + 5, task)

    def forget(self, task: Task) -> None:
        for token, owner in list(self.grants.items()):
            if owner is task:
                self.ended(task, token)

    def remember(self, task: Task, req: Request) -> None:
        argv = req.get("command", [])
        if req.get("remote"):
            if not task.remote:
                raise ValueError("An SSH controller can only save a remote launch")
            directory = req.get("cwd", "")
            if directory and (not directory.startswith("/") or not directory.isprintable()):
                raise ValueError("Invalid remote directory")
            if argv and not argv[0].isprintable():
                raise ValueError("Invalid remote executable")
            # Fix the local executable and keep peer arguments behind the separator.
            options = ["--cwd", directory] if directory else []
            argv = ["on-remote", *options, "--", *argv]
            cwd = str(HOME)
        else:
            cwd = req.get("cwd", task.cwd)
            if not Path(cwd).is_absolute():
                raise ValueError("A resume directory must be an absolute path")
        branch = "" if task.remote else self.ui.activity.worktrees.branch(cwd)
        self.ui.catalogue.remember(
            Launch.from_task(task, cwd, req.get("title", ""), argv, branch=branch)
        )
        self.ui.history_changed()

    def prepare(self, req: Request) -> object:
        token = req.get("token", "")
        op = req["op"]
        task = self.grants.get(token)
        if task is None:
            late = self.departed.get(token)
            if op in ("remember", "unlock") and late and late[0] > time.monotonic():
                if op == "remember":
                    self.remember(late[1], req)
                self.departed.pop(token)
                return None
            raise ValueError("Invalid or expired scope")
        if op == "lock":
            self.lock(task, token)
            return None
        if self.owners.get(task.id) != token:
            raise ValueError("Controller lock required. Run atowmctl lock")
        if op == "unlock":
            self.unlock(task)
            return None
        if op == "codex-sign-in":
            access = self.ui.codex_access
            if token not in self.action_grants or access is None:
                raise ValueError("Take Action controller required")
            error = SignedOut(rejected=req["rejected"], started=req["started"])
            access.signed_out(error, self.ui.take_action.codexHome)
            self.ui.change(task, "attention", str(error))
            return None
        if op == "refresh-apps":
            if not task.remote:
                raise ValueError("This workspace is local")
            menu = self.ui.ssh.applications(task.remote)
            if not menu:
                raise ValueError("SSH is not connected")
            menu.refresh(self.ui.notifications.error)
            return None
        if op == "status":
            return task.snapshot()
        if op == "close" and ("action" in req or req.get("force")):
            return self.ui.window_request(task, req)
        if op in TASK_ACTIONS:
            if op == "remember":
                self.remember(task, req)
                return None
            if op == "close":
                if not self.ui.close_workspace(task):
                    raise ValueError(self.ui.keys.last_workspace())
                return None
            self.ui.change(task, op, req.get("value", ""))
            return task.section
        return self.ui.window_request(task, req)

    def handle(self, req: Request) -> object:
        future: Future[object] = Future()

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
            result = future.result(timeout=30)
        except TimeoutError:
            # A stalled GTK loop must not execute a queued close after the caller gave up.
            if future.cancel():
                raise ValueError("Broker timed out before dispatch") from None
            raise OutcomeUnknown("Request still running. Inspect state before retrying.") from None
        if isinstance(result, Future):
            # Only the socket thread waits for placement or a close status change.
            try:
                return result.result(timeout=25)
            except TimeoutError:
                if req["op"] == "close":
                    raise OutcomeUnknown("Close status timed out. Check again.") from None
                raise OutcomeUnknown(
                    "Placement reply timed out. Inspect windows before retrying."
                ) from None
        return result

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

        server = Server(self.path, Handler)
        server.socket.setblocking(False)
        # macOS cannot reliably wake a listening socket with shutdown().
        # Watch a separate socket for EOF so an idle broker needs no timer.
        stop, self._wake = socket.socketpair()

        def serve() -> None:
            with server, stop:
                poll = select.poll()
                poll.register(server, select.POLLIN)
                poll.register(stop, select.POLLIN)
                while stop.fileno() not in dict(poll.poll()):
                    server.handle_request()

        self._thread = threading.Thread(target=serve, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._wake.close()
        self._thread.join()
