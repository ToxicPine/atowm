"""Observe one Codex window across app-server connections. Only locally initiated turns own workspace state."""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from uuid import UUID

from atowm_common import DEFAULT_TERMINAL

from .activity import Activity

APPROVALS = {
    "item/commandExecution/requestApproval",
    "item/fileChange/requestApproval",
    "item/permissions/requestApproval",
    "item/tool/requestUserInput",
    "mcpServer/elicitation/request",
}


@dataclass(eq=False)
class ConnectionState:
    """Request IDs are local to a connection and may be reused after reconnect."""

    pending: dict[int | str, tuple[str, str]] = field(default_factory=dict)
    resumes: set[int | str] = field(default_factory=set)
    pages: set[int | str] = field(default_factory=set)


class Hooks:
    def __init__(self, send: Callable[[Activity, str, list[str]], None]) -> None:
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

    def observe(self, source: ConnectionState, outgoing: bool, data: str | bytes) -> None:
        match outgoing, json.loads(data):
            case True, {"id": ident, "method": "thread/resume"}:
                source.resumes.add(ident)
            case True, {"id": ident, "method": "thread/turns/list", "params": {"threadId": s}} if (
                s == self.session and self.turn
            ):
                source.pages.add(ident)
            case False, {
                "result": {"thread": {"id": str(s), "ephemeral": False} as thread}
            } as reply if not thread.get("parentThreadId") and str(UUID(s)) == s:
                self.threads[s] = thread.get("name") or thread.get("preview") or ""
                resume = reply.get("id") in source.resumes
                source.resumes.discard(reply.get("id"))
                if s != self.session or not self.turn:
                    return
                # Only reconnect to our own turn. A daemon also serves other TUIs.
                turns = thread.get("turns", [])
                if resume or (self.source is None and any(t["id"] == self.turn for t in turns)):
                    self.source = source
                    self.completed(turns)
                    status = thread.get("status", {})
                    if self.turn and "activeFlags" in status:
                        self.active(status["activeFlags"])
            case True, {
                "id": ident,
                "method": "turn/start",
                "params": {"threadId": str(s), "input": list(items)},
            } if s in self.threads:
                text = next((i["text"] for i in items if isinstance(i.get("text"), str)), "")
                source.pending[ident] = s, text[:256]
            case False, {"id": ident} as reply if "method" not in reply:
                source.resumes.discard(ident)
                if ident in source.pages:
                    source.pages.remove(ident)
                    if self.source in (None, source) and self.turn:
                        self.completed(reply.get("result", {}).get("data", []))
                if ident not in source.pending:
                    return
                session, prompt = source.pending.pop(ident)
                match reply:
                    case {"result": {"turn": {"id": str(turn)}}}:
                        self.threads[session] = self.threads[session] or prompt
                        self.waiting.clear()
                        self.source = source
                        self.session, self.turn = session, turn
                        self.publish("working")
            case False, {
                "method": "thread/name/updated",
                "params": {"threadId": thread, "threadName": str(name)},
            } if thread in self.threads and name.strip() and name != self.threads[thread]:
                self.threads[thread] = name
                if thread == self.session and source is self.source:
                    self.publish(self.activity.state, bool(self.activity.attention))
            case False, {"method": method, "params": {"threadId": thread} as params} as msg if (
                thread == self.session and self.turn
            ):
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
                        self.waiting.add(msg["id"])
                        self.publish("working", True)
