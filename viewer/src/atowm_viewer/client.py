"""Only the fixed helper command crosses the SSH command line."""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
from dataclasses import dataclass
from typing import Any

from atowm_viewer import Target


@dataclass(frozen=True)
class RemoteApp:
    desktop: str
    name: str
    detail: str
    search: str
    session: str = ""

    def get_id(self) -> str:
        return self.desktop


def ssh_environment() -> dict[str, str]:
    # Even an overbroad SendEnv must not forward the viewer's controller grant.
    return {k: v for k, v in os.environ.items() if not k.startswith("ATOWM_")}


def response(data: bytes) -> dict[str, Any]:
    if not data:
        raise OSError("No response from atowm over SSH")
    reply = json.loads(data)
    if not isinstance(reply, dict) or reply.get("status") not in ("ok", "gone", "ready"):
        message = reply.get("error") if isinstance(reply, dict) else None
        raise ValueError(message if isinstance(message, str) else "Invalid remote response")
    return reply


def request(target: Target, op: str, *, control: str = "none", **fields: str) -> dict[str, Any]:
    result = subprocess.run(
        target.ssh(control=control),
        input=json.dumps(dict(op=op, **fields)).encode() + b"\n",
        capture_output=True,
        env=ssh_environment(),
        timeout=12,
    )
    if result.returncode:
        raise OSError(result.stderr.decode(errors="replace").strip()[:512] or "SSH connection failed")
    return response(result.stdout)


def discover(target: Target, control: str = "none") -> list[RemoteApp]:
    rows = request(target, "list", control=control, path=target.path).get("apps")
    if not isinstance(rows, list):
        raise ValueError("Missing remote application list")
    apps = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        values = [row.get(key, "") for key in ("desktop", "name", "detail", "search", "session")]
        if not all(isinstance(v, str) and "\0" not in v and len(v) < 8192 for v in values):
            continue
        desktop, name, detail, search, session = values
        if desktop and name and (not session or re.fullmatch("[0-9a-f]{32}", session)):
            apps.append(RemoteApp(desktop, name, detail, search, session))
    return apps


@dataclass
class Tunnel:
    process: subprocess.Popen[bytes]
    stream: socket.socket

    def stop(self) -> None:
        self.stream.close()
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait()


def attach(target: Target, session: str) -> Tunnel | None:
    """Only an explicit 'gone' ends a viewer. EOF and SSH failures are inconclusive."""
    stream, child = socket.socketpair()
    try:
        with child:
            process = subprocess.Popen(
                target.ssh(),
                stdin=child.fileno(),
                stdout=child.fileno(),
                env=ssh_environment(),
            )
    except OSError:
        stream.close()
        raise
    tunnel = Tunnel(process, stream)
    try:
        stream.settimeout(15)
        stream.sendall(json.dumps(dict(op="attach", session=session)).encode() + b"\n")
        # Never read ahead into the VNC greeting following the JSON line.
        with stream.makefile("rb", buffering=0) as reader:
            status = response(reader.readline(4096))["status"]
        if status == "ready":
            stream.settimeout(None)
            return tunnel
        if status != "gone":
            raise ValueError("Unexpected attachment response")
    except BaseException:
        tunnel.stop()
        raise
    tunnel.stop()
    return None
