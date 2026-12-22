"""Observe one Codex window across app-server connections. Only locally initiated turns own workspace state."""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid4

from atowm_common import DEFAULT_TERMINAL
from atowm_harness.activity import Activity

APPROVALS = {
    "item/commandExecution/requestApproval",
    "item/fileChange/requestApproval",
    "item/permissions/requestApproval",
    "item/tool/requestUserInput",
    "mcpServer/elicitation/request",
}


@dataclass
class PendingTurn:
    session: str
    skills: list[dict[str, str]]
    ident: str = field(default_factory=lambda: str(uuid4()))
    sent: bool = False


@dataclass(eq=False)
class ConnectionState:
    """Request IDs are local to a connection and may be reused after reconnect."""

    pending: dict[int | str, tuple[str, str]] = field(default_factory=dict)
    resumes: set[int | str] = field(default_factory=set)
    attached: str = ""
    ready: bool = False
    pages: set[int | str] = field(default_factory=set)


class Hooks:
    def __init__(
        self, send: Callable[[Activity, str, list[str]], None], initial: PendingTurn | None = None
    ) -> None:
        self.initial = initial
        self.send = send
        self.threads: dict[str, str] = {}
        self.source: ConnectionState | None = None
        self.session = self.turn = ""
        self.activity = Activity("idle")
        self.waiting: set[int | str] = set()

    def publish(self, state: str, waiting: bool = False) -> None:
        self.activity = Activity(state, "Codex needs your input." if waiting else "")
        name = self.threads[self.session]
        title = " ".join(name.replace("\0", "").split())[:72] or "Codex"
        # Never accept a local command or directory from the host.
        argv = [DEFAULT_TERMINAL, "--", "atowm-codex", "resume", self.session]
        self.send(self.activity, title, argv)

    def disconnected(self, source: ConnectionState) -> None:
        if self.source is source:
            self.source = None

    def finish(self, status: str = "stopped") -> None:
        if self.turn:
            self.turn = ""
            self.waiting.clear()
            self.publish(status)

    def active(self, flags: list[str]) -> None:
        if not flags:
            self.waiting.clear()
        self.publish("working", bool(flags))

    def completed(self, turns: list[dict[str, str]]) -> None:
        for turn in turns:
            if turn.get("id") == self.turn and turn.get("status") != "inProgress":
                self.finish(
                    {"completed": "complete", "interrupted": "stopped"}.get(turn["status"], "failed")
                )
                break

    def observe(self, source: ConnectionState, outgoing: bool, data: str | bytes) -> bool:
        """Consume only the reply to our own request, never a TUI frame."""
        message = json.loads(data)
        if outgoing:
            self.request(source, message)
        elif "method" in message:
            self.event(source, message)
        else:
            self.reply(source, message)
            if self.initial and message.get("id") == self.initial.ident:
                return True
        return False

    def start_pending(self, source: ConnectionState) -> str | None:
        initial = self.initial
        if not initial or initial.sent or source.attached != initial.session or not source.ready:
            return None
        # Claim before I/O. Losing the reply must never cause a second submission.
        initial.sent = True
        message = dict(
            id=initial.ident,
            method="turn/start",
            params=dict(threadId=initial.session, input=initial.skills),
        )
        self.request(source, message)
        return json.dumps(message)

    def request(self, source: ConnectionState, message: dict[str, Any]) -> None:
        match message:
            case {"id": ident, "method": "thread/resume"}:
                source.resumes.add(ident)
                source.attached = ""
                source.ready = False
            # After resuming, the TUI hydrates the transcript, then requests
            # the chat widget's goal and skill catalogue. A resume reply alone
            # can still race that history load and hide the first turn.
            case {"method": "thread/goal/get", "params": {"threadId": session}} if (
                session == source.attached
            ):
                source.ready = True
            case {"method": "skills/list"} if source.attached:
                source.ready = True
            case {"id": ident, "method": "thread/turns/list", "params": {"threadId": session}}:
                if session == self.session and self.turn:
                    source.pages.add(ident)
            case {
                "id": ident,
                "method": "turn/start",
                "params": {"threadId": str(session), "input": list(items)},
            } if session in self.threads:
                text = next((i["text"] for i in items if isinstance(i.get("text"), str)), "")
                source.pending[ident] = session, text[:256]

    def reply(self, source: ConnectionState, message: dict[str, Any]) -> None:
        ident = message.get("id")
        result = message.get("result", {})
        resume = ident in source.resumes
        source.resumes.discard(ident)
        if ident in source.pages:
            source.pages.remove(ident)
            if self.source in (None, source) and self.turn:
                self.completed(result.get("data", []))
        elif ident in source.pending:
            session, prompt = source.pending.pop(ident)
            if "error" in message and self.initial and ident == self.initial.ident:
                self.session = session
                self.publish("failed")
            match result:
                case {"turn": {"id": str(turn)}}:
                    self.threads[session] = self.threads[session] or prompt
                    self.waiting.clear()
                    self.source = source
                    self.session, self.turn = session, turn
                    self.publish("working")
        else:
            match result:
                case {"thread": {"id": str(session), "ephemeral": False} as thread} if (
                    not thread.get("parentThreadId") and str(UUID(session)) == session
                ):
                    self.threads[session] = thread.get("name") or thread.get("preview") or ""
                    if resume:
                        source.attached = session
                    if session == self.session and self.turn:
                        self.reconcile(source, thread, resume)

    def reconcile(self, source: ConnectionState, thread: dict[str, Any], resume: bool) -> None:
        # A daemon serves many TUIs. Only resume the turn this window started.
        turns = thread.get("turns", [])
        if not resume:
            if self.source is not None or not any(t["id"] == self.turn for t in turns):
                return
        self.source = source
        self.completed(turns)
        status = thread.get("status", {})
        if self.turn and "activeFlags" in status:
            self.active(status["activeFlags"])

    def event(self, source: ConnectionState, message: dict[str, Any]) -> None:
        method = message["method"]
        params = message.get("params", {})
        session = params.get("threadId")
        if method == "thread/name/updated":
            name = params.get("threadName", "")
            if session in self.threads and name.strip() and name != self.threads[session]:
                self.threads[session] = name
                if session == self.session and source is self.source:
                    self.publish(self.activity.state, bool(self.activity.attention))
            return

        if session != self.session or not self.turn:
            return
        if self.source is None and (
            params.get("turnId") == self.turn or params.get("turn", {}).get("id") == self.turn
        ):
            self.source = source
        if source is not self.source:
            return

        match method, params:
            case "turn/completed", {"turn": turn}:
                self.completed([turn])
            case "thread/status/changed", {"status": {"type": "active", "activeFlags": flags}}:
                self.active(flags)
            case "serverRequest/resolved", {"requestId": ident} if ident in self.waiting:
                self.waiting.remove(ident)
                if not self.waiting:
                    self.publish("working")
            case _, _ if method in APPROVALS and params.get("turnId", self.turn) == self.turn:
                self.waiting.add(message["id"])
                self.publish("working", True)
