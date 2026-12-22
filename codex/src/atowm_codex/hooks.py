"""Observe one Codex connection. Only locally initiated turns own workspace state."""

import json
import os
from collections.abc import Callable
from uuid import UUID

from atowm_common import DEFAULT_TERMINAL
from atowm_tools.ipc import request

APPROVALS = {
    "item/commandExecution/requestApproval",
    "item/fileChange/requestApproval",
    "item/permissions/requestApproval",
    "item/tool/requestUserInput",
    "mcpServer/elicitation/request",
}


def report(op: str, **fields: object) -> bool:
    # The broker checks controller ownership on every operation.
    try:
        request({"op": op, **fields}, timeout=3)
        return True
    except (ValueError, OSError):
        return False


class Hooks:
    def __init__(self, send: Callable[..., bool]) -> None:
        self.send = send
        self.threads: dict[str, str] = {}
        self.pending: dict[int | str, tuple[str, str]] = {}
        self.session = self.turn = ""
        self.waiting: set[int | str] = set()

    def remember(self) -> None:
        name = self.threads[self.session]
        self.send("title", value=" ".join(name.replace("\0", "").split())[:72] or "Codex")
        # Never accept a local command or directory from the host.
        argv = [DEFAULT_TERMINAL, "--", "atowm-codex", "resume", self.session]
        self.send("remember", command=argv, cwd=os.getcwd())

    def finish(self, status: str = "stopped") -> None:
        if self.waiting:
            self.waiting.clear()
            self.send("ack")
        if self.turn:
            self.turn = ""
            self.send(status)

    def observe(self, outgoing: bool, data: str | bytes) -> None:
        match outgoing, json.loads(data):
            case False, {"result": {"thread": {"id": str(s), "ephemeral": False} as thread}} if (
                not thread.get("parentThreadId") and str(UUID(s)) == s
            ):
                self.threads[s] = thread.get("name") or thread.get("preview") or ""
            case True, {
                "id": ident,
                "method": "turn/start",
                "params": {"threadId": str(s), "input": list(items)},
            } if s in self.threads:
                text = next((i["text"] for i in items if isinstance(i.get("text"), str)), "")
                self.pending[ident] = s, text[:256]
            case False, {"id": ident} as reply if "method" not in reply and ident in self.pending:
                session, prompt = self.pending.pop(ident)
                match reply:
                    case {"result": {"turn": {"id": str(turn)}}}:
                        self.finish()
                        self.threads[session] = self.threads[session] or prompt
                        if not self.send("lock"):
                            self.session = ""
                            return
                        if self.session != session:
                            self.session = session
                            self.remember()
                        self.turn = turn
                        self.send("working")
            case False, {
                "method": "thread/name/updated",
                "params": {"threadId": thread, "threadName": str(name)},
            } if thread in self.threads and name.strip() and name != self.threads[thread]:
                self.threads[thread] = name
                if thread == self.session:
                    self.remember()
            case False, {"method": method, "params": {"threadId": thread} as params} as msg if (
                thread == self.session
            ):
                match method, params:
                    case "turn/completed", {"turn": {"id": turn, "status": status}} if turn == self.turn:
                        self.finish(
                            {"completed": "complete", "interrupted": "stopped"}.get(status, "failed")
                        )
                    case "serverRequest/resolved", {"requestId": ident} if ident in self.waiting:
                        self.waiting.remove(ident)
                        if not self.waiting:
                            self.send("ack")
                    case _, _ if (
                        method in APPROVALS
                        and self.turn
                        and params.get("turnId", self.turn) == self.turn
                    ):
                        self.waiting.add(msg["id"])
                        self.send("attention", value="Codex needs your input.")
