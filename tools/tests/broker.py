"""The desktop's side of a workspace socket, with one workspace and no windows."""

import json
import secrets
import threading
import time
from collections.abc import Callable
from pathlib import Path
from socketserver import StreamRequestHandler, ThreadingUnixStreamServer
from types import TracebackType
from typing import Any

from atowm_common.protocol import RUN_ACTIONS, NotPlaced, OutcomeUnknown


class Broker:
    def __init__(self, folder: Path) -> None:
        self.socket, self.file = folder / "broker", folder / "workspace.lock"
        self.tokens: set[str] = set()
        self.owner: str | None = None
        self.title, self.state, self.attention = "Test", "idle", ""
        self.started = 0.0
        self.saved: list[list[str]] = []
        self.requests: list[dict[str, Any]] = []
        # Called after each report, and for every operation that is not one.
        self.reported: Callable[[str], None] | None = None
        self.window: Callable[[dict[str, Any]], object] = lambda _: None

    def grant(self) -> dict[str, str]:
        self.tokens.add(token := secrets.token_hex(16))
        return dict(ATOWM_SOCKET=str(self.socket), ATOWM_TOKEN=token, ATOWM_TASK="workspace")

    def lock(self, token: str) -> None:
        if self.owner == token:
            return
        if self.owner:
            raise ValueError("Another application controls this workspace")
        # A new file each time, so a restarted agent can recognize its own lock.
        self.file.touch(exist_ok=False)
        self.owner = token

    def unlock(self) -> None:
        self.file.unlink()
        self.owner = None
        if self.state == "working":
            self.state = "stopped"

    def ended(self, token: str) -> None:
        self.tokens.remove(token)
        if self.owner == token:
            self.unlock()

    def status(self) -> dict[str, object]:
        return dict(title=self.title, state=dict(kind=self.state), attention=self.attention)

    def answer(self, request: dict[str, Any]) -> object:
        token, op = request.pop("token"), request["op"]
        self.requests.append(request)
        if token not in self.tokens:
            raise ValueError("Invalid or expired scope")
        if op == "lock":
            return self.lock(token)
        if self.owner != token:
            raise ValueError("Controller lock required. Run atowmctl lock")
        match op:
            case "unlock":
                return self.unlock()
            case "status":
                return self.status()
            case "remember":
                self.saved.append(request["command"])
                return None
            case "title":
                self.title = request["value"]
            case "attention":
                self.attention = request["value"] or "Needs attention"
            case "ack":
                self.attention = ""
            case state if state in RUN_ACTIONS:
                if state == "working" != self.state:
                    self.started = time.monotonic()
                self.state = state
            case _:
                return self.window(request)
        if self.reported:
            self.reported(op)
        return "Active"

    def __enter__(self) -> "Broker":
        turn = threading.Lock()

        class Handler(StreamRequestHandler):
            def handle(handler) -> None:
                try:
                    with turn:
                        reply = {"result": self.answer(json.loads(handler.rfile.readline()))}
                except OutcomeUnknown as error:
                    reply = {"error": str(error), "outcome": "unknown"}
                except NotPlaced as error:
                    reply = {"error": str(error), "outcome": "not_placed"}
                except ValueError as error:
                    reply = {"error": str(error)}
                handler.wfile.write(json.dumps(reply).encode() + b"\n")

        class Server(ThreadingUnixStreamServer):
            daemon_threads = True

        self.server = Server(str(self.socket), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.02,))
        self.thread.start()
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
