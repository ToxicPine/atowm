"""JSON lines over a session-local socket. Only the UI thread changes workspace state."""

from __future__ import annotations

import json
import secrets
import socket
import socketserver
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from atowm_common.protocol import MAX_REQUEST_BYTES, RUN_ACTIONS, NotPlaced, OutcomeUnknown

from atowm.model import LAST_WORKSPACE, TASK_ACTIONS, Launch, Task
from atowm.scopes.protocol import Request, parse_request

if TYPE_CHECKING:
    from atowm.session.shell import Shell


@dataclass
class Activity:
    state: str
    attention: str = ""


class Control:
    def __init__(self, path: Path, ui: Shell, dispatch: Callable[[Callable[[], bool]], object]) -> None:
        self.path, self.ui, self.dispatch = str(path), ui, dispatch
        self.grants: dict[str, Task] = {}
        self.owners: dict[str, str] = {}
        self.shared: dict[str, dict[str, Activity]] = {}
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

    def publish(self, task: Task, members: dict[str, Activity]) -> None:
        states = {member.state for member in members.values()}
        state = next((s for s in ("working", "failed", "stopped", "complete") if s in states), "idle")
        attention = next((m.attention for m in members.values() if m.attention), "")
        self.ui.change(task, state)
        if task.attention != attention:
            self.ui.change(task, "attention" if attention else "ack", attention)

    def share(self, task: Task, token: str, state: str, message: str) -> None:
        # Only the existing owner can opt an exclusive workspace into sharing.
        if task.id not in self.shared:
            self.lock(task, token)
        members = self.shared.setdefault(task.id, {})
        members[token] = Activity(state, message.strip()[:240])
        self.publish(task, members)

    def dismiss(self, task: Task) -> None:
        # A desktop acknowledgement applies to all requests currently displayed.
        for member in self.shared.get(task.id, {}).values():
            member.attention = ""

    def unlock(self, task: Task, token: str) -> None:
        self.ui.cancel_placements(task, token)
        members = self.shared.get(task.id)
        if members:
            del members[token]
            if members:
                self.owners[task.id] = next(iter(members))
                self.publish(task, members)
                return
            del self.shared[task.id]
        self.lock_path(task).unlink(missing_ok=True)
        del self.owners[task.id]
        if members is not None and task.attention:
            self.ui.change(task, "ack")
        if task.working:
            self.ui.change(task, "stopped")

    def grant(self, task: Task) -> dict[str, str]:
        token = secrets.token_urlsafe(32)
        self.grants[token] = task
        return dict(ATOWM_SOCKET=self.path, ATOWM_TOKEN=token, ATOWM_TASK=task.id, ATOWM_CWD=task.cwd)

    def ended(self, task: Task, token: str) -> None:
        self.grants.pop(token, None)
        if token in self.shared.get(task.id, {}):
            self.unlock(task, token)
            return
        if self.owners.get(task.id) != token:
            return
        self.unlock(task, token)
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
            cwd = str(Path.home())
        else:
            cwd = req.get("cwd", task.cwd)
            if not Path(cwd).is_absolute():
                raise ValueError("A resume directory must be an absolute path")
        branch = "" if task.remote else self.ui.activity.worktrees.branch(cwd)
        self.ui.catalogue.remember(Launch.from_task(task, cwd, req.get("title", ""), argv, branch=branch))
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
        if op == "share":
            self.share(task, token, req["state"], req.get("value", ""))
            return "owner" if self.owners[task.id] == token else "member"
        members = self.shared.get(task.id, {})
        if op == "unlock" and (self.owners.get(task.id) == token or token in members):
            self.unlock(task, token)
            return None
        if token in members and op in (*RUN_ACTIONS, "attention", "ack"):
            member = members[token]
            if op in RUN_ACTIONS:
                member.state = op
            elif op == "attention":
                member.attention = req.get("value", "").strip()[:240] or "Needs attention"
            else:
                member.attention = ""
            self.publish(task, members)
            return task.section
        if self.owners.get(task.id) != token:
            raise ValueError("Controller lock required. Run atowmctl lock")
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
        if op in TASK_ACTIONS:
            if op == "remember":
                self.remember(task, req)
                return None
            if op == "close":
                if not self.ui.close_workspace(task):
                    raise ValueError(LAST_WORKSPACE)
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
            # Only this connection waits for the client to map. GTK must keep
            # dispatching window events, close requests and lock handoffs.
            try:
                return result.result(timeout=25)
            except TimeoutError:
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

        self.server = Server(self.path, Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        # On Linux shutting down the listener wakes serve_forever's poll
        # immediately. Existing client sockets are independent of the listener.
        with suppress(OSError):
            self.server.socket.shutdown(socket.SHUT_RDWR)
        self.server.shutdown()
        self.server.server_close()
