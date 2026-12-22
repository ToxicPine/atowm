"""Translate native local hooks and per-client app-server events into controller reports."""

import json
import os
import socket
import stat
import sys
from collections.abc import Callable
from typing import Any
from uuid import UUID

from atowm_common import DEFAULT_TERMINAL
from atowm_tools.ipc import request

EVENTS = ("UserPromptSubmit", "PermissionRequest", "PostToolUse", "Stop", "Interrupt")
APPROVALS = {
    "item/commandExecution/requestApproval",
    "item/fileChange/requestApproval",
    "item/permissions/requestApproval",
    "item/tool/requestUserInput",
    "mcpServer/elicitation/request",
}
type Message = dict[str, Any]


def main() -> None:
    """The native hook never needs the controller token or the full transcript."""
    path = os.getenv("ATOWM_CODEX_EVENTS")
    if not path:
        return
    try:
        event = json.load(sys.stdin)
        if event.get("agent_id") or event.get("hook_event_name") not in EVENTS:
            return
        data = {k: event.get(k) for k in ("hook_event_name", "session_id", "turn_id", "cwd")}
        if event["hook_event_name"] == "UserPromptSubmit":
            # Ephemeral sessions have no saved transcript or valid resume command.
            transcript = event.get("transcript_path")
            if not transcript:
                return
            data["prompt"] = event.get("prompt", "")[:256]
            data["transcript"] = transcript
            # Record the offset before returning control to Codex. A quick failure
            # may already have been written by the time the wrapper runs.
            data["offset"] = os.path.getsize(transcript)
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as channel:
            channel.settimeout(1)
            channel.sendto(json.dumps(data).encode(), path)
    except (ValueError, OSError):
        pass  # A closed workspace must not block a turn.


class Reports:
    """One foreground conversation per wrapper. Never accept an executable from the peer."""

    def __init__(self, remote: bool) -> None:
        self.remote = remote
        self.session = self.turn = ""
        self.waiting = False
        self.cwd = ""
        self.transcript = ""
        self.offset = 0

    def send(self, op: str, **fields: object) -> bool:
        try:
            request({"op": op, **fields}, timeout=3)
            return True
        except (ValueError, OSError):
            return False

    def remember(self, name: str) -> None:
        title = " ".join(name.replace("\0", "").split())[:72] or "Codex"
        self.send("title", value=title)
        argv = [DEFAULT_TERMINAL, "--", "atowm-codex", "resume", self.session]
        if self.remote:
            self.send("remember", frontend=True, command=argv)
        else:
            self.send("remember", cwd=self.cwd, command=argv)

    def handle(self, event: Message) -> None:
        session = event.get("session_id")
        if not isinstance(session, str):
            return
        try:
            session = str(UUID(session))
        except ValueError:
            return
        kind, turn = event.get("hook_event_name"), event.get("turn_id")
        if kind == "UserPromptSubmit":
            if not self.send("lock"):
                return
            if self.waiting:
                self.send("ack")
                self.waiting = False
            if self.session != session:
                self.session = session
                self.cwd = event.get("cwd") or os.getcwd()
                self.remember(event.get("prompt") or "Codex")
            self.turn = turn
            self.transcript = event.get("transcript", "")
            self.offset = event.get("offset", 0)
            self.send("working")
        elif session == self.session and kind == "Rename":
            self.remember(event["prompt"])
        elif session == self.session and self.turn and turn == self.turn:
            if kind == "PermissionRequest":
                self.waiting = True
                self.send("attention", value="Codex needs your input.")
            elif kind in ("PostToolUse", "Stop", "Failed", "Interrupt"):
                if self.waiting:
                    self.send("ack")
                    self.waiting = False
                if kind != "PostToolUse":
                    self.turn = self.transcript = ""
                    self.send({"Stop": "complete", "Failed": "failed", "Interrupt": "stopped"}[kind])

    def check_failure(self) -> None:
        """Codex skips Stop on model errors. Only a terminal event rules out retries."""
        if not self.transcript:
            return
        try:
            info = os.stat(self.transcript)
            if not stat.S_ISREG(info.st_mode) or info.st_size <= self.offset:
                return
            with open(self.transcript, "rb") as stream:
                stream.seek(self.offset)
                for line in stream:
                    if not line.endswith(b"\n"):
                        break  # Retry an incomplete JSON line on the next read.
                    self.offset += len(line)
                    if b'"task_complete"' not in line:
                        continue
                    try:
                        record = json.loads(line)
                    except ValueError:
                        continue
                    match record:
                        case {
                            "type": "event_msg",
                            "payload": {"type": "task_complete", "turn_id": turn, "error": error},
                        } if turn == self.turn and error:
                            self.handle(
                                dict(hook_event_name="Failed", session_id=self.session, turn_id=turn)
                            )
                            return
        except OSError:
            # Removing a session while the TUI is open must not stop other hooks.
            self.transcript = ""

    def close(self) -> None:
        # A noninteractive client can exit before the first periodic read.
        self.check_failure()
        if self.waiting:
            self.send("ack")
        if self.turn:
            self.send("stopped")


class AppServerHooks:
    """Correlate replies on this connection. Other clients may broadcast thread notifications."""

    def __init__(self, emit: Callable[[Message], object]) -> None:
        self.emit = emit
        self.threads: dict[str, str] = {}
        self.pending: dict[int | str, tuple[str, str]] = {}
        self.session = self.turn = ""
        self.waiting: set[int | str] = set()

    def event(self, kind: str, prompt: str = "") -> None:
        self.emit(dict(hook_event_name=kind, session_id=self.session, turn_id=self.turn, prompt=prompt))

    def observe(self, outgoing: bool, data: str | bytes) -> None:
        match outgoing, json.loads(data):
            # Codex also starts temporary threads for titles and recaps. Only
            # follow persisted, top-level threads returned to this client.
            case False, {"result": {"thread": {"id": str(s), "ephemeral": False} as thread}} if (
                not thread.get("parentThreadId")
            ):
                self.threads[s] = thread.get("name") or thread.get("preview") or ""
            case True, {
                "id": ident,
                "method": "turn/start",
                "params": {"threadId": str(s), "input": list(items)},
            } if s in self.threads:
                text = next((i["text"] for i in items if isinstance(i.get("text"), str)), "")
                self.pending[ident] = s, (self.threads[s] or text)[:256]
            case False, {"id": ident} as reply if "method" not in reply and ident in self.pending:
                session, prompt = self.pending.pop(ident)
                match reply:
                    case {"result": {"turn": {"id": str(turn)}}}:
                        self.threads[session] = prompt
                        self.session, self.turn = session, turn
                        self.waiting.clear()
                        self.event("UserPromptSubmit", prompt)
            case False, {"method": method, "params": {"threadId": thread} as params} as msg if (
                thread == self.session
            ):
                match method, params:
                    case "thread/name/updated", {"threadName": str(name)} if (
                        name.strip() and name != self.threads[thread]
                    ):
                        self.threads[thread] = name
                        self.event("Rename", name)
                    case "turn/completed", {"turn": {"id": turn, "status": status}} if turn == self.turn:
                        self.event(
                            {"completed": "Stop", "interrupted": "Interrupt"}.get(status, "Failed")
                        )
                        self.turn = ""
                        self.waiting.clear()
                    case "serverRequest/resolved", {"requestId": ident} if ident in self.waiting:
                        self.waiting.remove(ident)
                        if not self.waiting:
                            self.event("PostToolUse")
                    case _, _ if (
                        method in APPROVALS
                        and self.turn
                        and params.get("turnId", self.turn) == self.turn
                    ):
                        self.waiting.add(msg["id"])
                        self.event("PermissionRequest")
