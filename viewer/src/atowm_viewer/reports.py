"""An SSH peer can report activity for this window, never use the local grant."""

import json
import os
import socketserver
import tempfile
import threading
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path

from atowm_common.protocol import RUN_ACTIONS, OutcomeUnknown
from atowm_tools.ipc import request

LIMIT = 8192


class Reports(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        self.connection.settimeout(3)
        try:
            line = self.rfile.readline(LIMIT + 1)
            if len(line) > LIMIT or not line.endswith(b"\n"):
                raise ValueError("Invalid report length")
            data = json.loads(line)
            if not isinstance(data, dict) or data.get("op") not in (
                "remember",
                "refresh-apps",
                "lock",
                "share",
                "unlock",
                "title",
                "attention",
                "ack",
                *RUN_ACTIONS,
            ):
                raise ValueError("Only controller reports are allowed over SSH")
            # Reconstruct the request. The local IPC client supplies its own
            # credential and the broker checks ownership on every operation.
            if data["op"] == "remember":
                # The broker binds this to the existing SSH workspace. The peer
                # cannot choose another host or register a local executable.
                report = {k: data[k] for k in ("op", "cwd", "title", "command") if k in data}
                report["remote"] = True
            elif data["op"] == "share":
                report = {k: data[k] for k in ("op", "state", "value") if k in data}
            else:
                report = {k: data[k] for k in ("op", "value") if k in data}
            reply = {"result": request(report, timeout=3)}
        except OutcomeUnknown as error:
            reply = {"error": str(error), "outcome": "unknown"}
        except (ValueError, RecursionError) as error:
            reply = {"error": str(error)}
        except OSError:
            reply = {"error": "Controller unavailable"}
        try:
            self.wfile.write(json.dumps(reply).encode() + b"\n")
        except OSError:
            pass


@contextmanager
def reports() -> Iterator[str]:
    """One private listener per local process, shared by its reconnects."""
    if not os.getenv("ATOWM_SOCKET") or not os.getenv("ATOWM_TOKEN"):
        yield ""
        return
    with ExitStack() as stack:
        try:
            folder = stack.enter_context(tempfile.TemporaryDirectory(dir=os.getenv("XDG_RUNTIME_DIR")))
            path = str(Path(folder) / "reports")
            server = stack.enter_context(socketserver.UnixStreamServer(path, Reports))
        except OSError:
            # An unavailable or overlong runtime path must not block a login.
            yield ""
            return
        threading.Thread(target=server.serve_forever, daemon=True).start()
        stack.callback(server.shutdown)
        yield path
