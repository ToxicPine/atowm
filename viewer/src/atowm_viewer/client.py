"""Only the fixed helper command crosses the SSH command line."""

from __future__ import annotations

import json
import os
import re
import secrets
import socket
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from atowm_viewer import Target


@dataclass(frozen=True)
class RemoteApp:
    desktop: str
    name: str
    detail: str
    search: str

    def get_id(self) -> str:
        return self.desktop


@dataclass(frozen=True)
class RemoteSession:
    desktop: str
    name: str
    session: str


def ssh_environment() -> dict[str, str]:
    # Even an overbroad SendEnv must not forward the viewer's controller grant.
    return {k: v for k, v in os.environ.items() if not k.startswith("ATOWM_")}


def response(data: bytes) -> dict[str, Any]:
    if not data:
        raise OSError("No response from atowm over SSH")
    reply = json.loads(data)
    if not isinstance(reply, dict) or reply.get("status") not in ("ok", "gone", "ready", "reports"):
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
        # Older hosts mixed existing sessions into the application catalogue.
        if not isinstance(row, dict) or "session" in row:
            continue
        values = [row.get(key, "") for key in ("desktop", "name", "detail", "search")]
        if not all(isinstance(v, str) and "\0" not in v and len(v) < 8192 for v in values):
            continue
        desktop, name, detail, search = values
        if desktop and name:
            apps.append(RemoteApp(desktop, name, detail, search))
    return apps


def sessions(target: Target, control: str = "none") -> list[RemoteSession]:
    rows = request(target, "sessions", control=control, path=target.path).get("sessions")
    if not isinstance(rows, list):
        raise ValueError("Missing remote session list")
    windows = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        values = [row.get(key) for key in ("desktop", "name", "session")]
        if not all(isinstance(v, str) and v and "\0" not in v and len(v) < 8192 for v in values):
            continue
        desktop, name, session = values
        if re.fullmatch("[0-9a-f]{32}", session):
            windows.append(RemoteSession(desktop, name, session))
    return windows


@dataclass
class Tunnel:
    process: subprocess.Popen[bytes]
    stream: socket.socket
    control: str = ""

    def stop(self) -> None:
        self.stream.close()
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait()
        if self.control:
            Path(self.control).unlink(missing_ok=True)


def forward_reports(control: str, local: str, remote: object, session: str) -> None:
    # The peer supplies a path, never an SSH forwarding expression or TCP port.
    if not isinstance(remote, str) or not re.fullmatch(
        rf"/[a-zA-Z0-9_./-]+/atowm-vnc-{re.escape(session)}/reports", remote
    ):
        return
    try:
        # Ask only this attachment's private master. No second login and no
        # forwards inherited from ~/.ssh/config, even on a reconnect.
        subprocess.run(
            [
                "ssh",
                "-F",
                "/dev/null",
                "-S",
                control,
                "-O",
                "forward",
                "-R",
                f"{remote}:{local}",
                "atowm",
            ],
            env=ssh_environment(),
            stdin=subprocess.DEVNULL,
            timeout=3,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass  # Reporting is optional. A restricted sshd can still serve VNC.


def attach(target: Target, session: str, local: str = "") -> Tunnel | None:
    """Only an explicit 'gone' ends a viewer. EOF and SSH failures are inconclusive."""
    message = dict(op="attach", session=session)
    control = ""
    if local:
        control = str(Path(local).with_name(secrets.token_hex(8)))
        command = target.ssh(control=control, master=True)
        message["reports"] = "1"
    else:
        command = target.ssh()
    stream, child = socket.socketpair()
    try:
        with child:
            process = subprocess.Popen(
                command,
                stdin=child.fileno(),
                stdout=child.fileno(),
                env=ssh_environment(),
            )
    except OSError:
        stream.close()
        raise
    tunnel = Tunnel(process, stream, control)
    try:
        stream.settimeout(15)
        stream.sendall(json.dumps(message).encode() + b"\n")
        # Never read ahead into the VNC greeting following the JSON line.
        with stream.makefile("rb", buffering=0) as reader:
            reply = response(reader.readline(4096))
            if local and reply["status"] == "reports":
                forward_reports(control, local, reply.get("socket"), session)
                reply = response(reader.readline(4096))
            status = reply["status"]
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
