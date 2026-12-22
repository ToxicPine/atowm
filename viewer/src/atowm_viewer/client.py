"""Only the fixed helper command crosses the SSH command line."""

from __future__ import annotations

import json
import re
import secrets
import socket
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from atowm_common import icons
from atowm_common.protocol import DISPLAY_ID, valid_text

from atowm_viewer import Target, ssh_environment


@dataclass(frozen=True)
class RemoteApp:
    desktop: str
    name: str
    detail: str
    search: str
    icon: str = ""

    def get_id(self) -> str:
        return self.desktop


@dataclass(frozen=True)
class RemoteSession:
    desktop: str
    name: str
    session: str
    target: Target


class DisplayPending(ValueError):
    """The host is still waiting for the first application window."""


class RequestError(ValueError):
    """A short, visible status and a diagnostic for the tooltip or notification."""

    def __init__(self, summary: str, detail: str = "") -> None:
        self.summary = summary
        super().__init__(detail or summary)


class Rejected(RequestError):
    """An explicit refusal, as distinct from losing the reply to a possible launch."""


def response(data: bytes) -> dict[str, Any]:
    if not data:
        raise RequestError("No reply from atowm-remote")
    try:
        reply = json.loads(data)
    except (ValueError, RecursionError) as error:
        raise RequestError("Invalid reply from atowm-remote") from error
    if not isinstance(reply, dict):
        raise RequestError("Invalid reply from atowm-remote")
    status = reply.get("status")
    if status == "pending" or reply.get("error") == "Waiting for remote display":
        # Older helpers only sent the error text.
        raise DisplayPending("Waiting for remote display")
    if status == "unknown":
        raise RequestError("The host could not confirm the request")
    if status == "error" and valid_text(message := reply.get("error")):
        summary = reply.get("summary")
        raise Rejected(summary if valid_text(summary) else "Remote request failed", message)
    if status not in ("ok", "gone", "ready", "reports"):
        raise RequestError("Invalid reply from atowm-remote")
    return reply


class Scan:
    """Cancel the SSH children of one read-only menu or recovery scan."""

    def __init__(self) -> None:
        self.cancelled = False
        self._lock = threading.Lock()
        self._children: set[subprocess.Popen[bytes]] = set()

    def cancel(self) -> None:
        # Called on GTK. The worker owns communicate() and reaps the child.
        with self._lock:
            self.cancelled = True
            for child in self._children:
                child.kill()

    def run(self, command: list[str], payload: bytes) -> subprocess.CompletedProcess[bytes]:
        if self.cancelled:
            raise RequestError("Scan cancelled")
        with subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=ssh_environment(),
        ) as child:
            with self._lock:
                # Cancellation may have raced the fork. Never hold the lock
                # across process startup, network I/O or wait().
                if self.cancelled:
                    child.kill()
                    raise RequestError("Scan cancelled")
                self._children.add(child)
            try:
                out, err = child.communicate(payload, timeout=12)
                return subprocess.CompletedProcess(command, child.returncode, out, err)
            except BaseException:
                child.kill()
                raise
            finally:
                with self._lock:
                    self._children.remove(child)


def request(
    target: Target, op: str, *, control: str = "none", scan: Scan | None = None, **fields: str
) -> dict[str, Any]:
    command = target.ssh(control=control)
    payload = json.dumps(dict(op=op, **fields)).encode() + b"\n"
    try:
        if scan:
            result = scan.run(command, payload)
        else:
            result = subprocess.run(
                command, input=payload, capture_output=True, env=ssh_environment(), timeout=12
            )
    except subprocess.TimeoutExpired as error:
        raise RequestError("Remote request timed out") from error
    except OSError as error:
        raise Rejected("Could not start SSH", str(error)) from error
    if result.returncode:
        detail = result.stderr.decode(errors="replace").strip()[:512]
        if result.returncode == 255:
            raise RequestError("SSH connection failed", detail)
        if result.returncode in (126, 127):
            raise Rejected("atowm-remote unavailable", detail)
        raise RequestError("Remote command failed", detail)
    return response(result.stdout)


type CloseResult = Literal["gone", "last", "other"]


def close_window(target: Target, session: str, key: str, control: str = "none") -> CloseResult:
    return close_result(request(target, "close", session=session, key=key, control=control))


def close_result(reply: dict[str, Any]) -> CloseResult:
    """An acknowledgement concerns one window. Only 'gone' confirms the display ended."""
    if reply["status"] == "gone":
        return "gone"
    # Older hosts acknowledged the request without reporting the window count.
    last = reply.get("last_window", True)
    if reply["status"] != "ok" or not isinstance(last, bool):
        raise ValueError("Unexpected close response")
    return "last" if last else "other"


@dataclass
class Lookup:
    """Ask for evidence of one earlier operation, never for another execution."""

    op: Literal["start", "close"]
    key: str
    reply: dict[str, Any] | None = None

    def read(self, packet: dict[str, Any]) -> None:
        receipt = packet.get("receipt")
        if isinstance(receipt, dict):
            self.reply = receipt

    def check(self, target: Target, session: str, control: str) -> None:
        self.read(
            request(target, "receipt", session=session, check=self.op, key=self.key, control=control)
        )

    @property
    def pending(self) -> bool:
        return self.reply is not None and self.reply.get("status") == "pending"

    @property
    def refusal(self) -> str:
        if self.reply and self.reply.get("status") == "error":
            message = self.reply.get("error")
            if valid_text(message):
                return message
        return ""


def _valid_text(value: object) -> bool:
    # A remote entry may become a label or a process argument.
    return valid_text(value) and len(value) < 8192


@dataclass(frozen=True)
class RemoteMenu:
    apps: list[RemoteApp]
    revision: str = ""


def discover(
    target: Target,
    control: str = "none",
    previous: RemoteMenu | None = None,
    *,
    scan: Scan | None = None,
) -> RemoteMenu:
    # The catalogue belongs to the login. Older helpers require a path field.
    fields = {"revision": previous.revision} if previous and previous.revision else {}
    reply = request(target, "list", control=control, scan=scan, path="", **fields)
    revision = reply.get("revision", "")
    if not isinstance(revision, str) or (revision and not icons.KEY.fullmatch(revision)):
        raise ValueError("Invalid remote menu revision")
    if previous and revision and revision == previous.revision and "apps" not in reply:
        return previous
    rows = reply.get("apps")
    if not isinstance(rows, list):
        raise ValueError("Missing remote application list")
    apps = []
    seen = set()
    for row in rows:
        # Older hosts mixed existing sessions into the application catalogue.
        if not isinstance(row, dict) or "session" in row:
            continue
        values = [row.get(key, "") for key in ("desktop", "name", "detail", "search")]
        if not all(_valid_text(v) for v in values):
            continue
        desktop, name, detail, search = values
        if desktop and name and desktop not in seen:
            seen.add(desktop)
            key = row.get("icon")
            icon = key if isinstance(key, str) and icons.KEY.fullmatch(key) else ""
            apps.append(RemoteApp(desktop, name, detail, search, icon))
    return RemoteMenu(apps, revision)


def fetch_icons(
    target: Target, apps: tuple[RemoteApp, ...], control: str = "none", *, scan: Scan | None = None
) -> dict[str, icons.Decoded]:
    desktops = "\n".join(app.desktop for app in apps)
    data = request(target, "icons", control=control, scan=scan, desktops=desktops).get("icons")
    if not isinstance(data, dict):
        raise ValueError("Missing remote icons")
    return {app.icon: image for app in apps if (image := icons.unpack(data.get(app.icon)))}


def sessions(target: Target, control: str = "none", *, scan: Scan | None = None) -> list[RemoteSession]:
    """One account-wide scan. The host can supply a folder, never another SSH endpoint."""
    try:
        rows = request(target, "sessions", control=control, scan=scan, scope="device").get("sessions")
    except Rejected as error:
        if str(error) == "'path'":  # Older helpers require one project per query.
            raise Rejected("Update atowm-remote to recover windows across folders") from error
        raise
    if not isinstance(rows, list):
        raise ValueError("Missing remote session list")
    windows = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        values = [row.get(key) for key in ("desktop", "name", "session")]
        if not all(v and _valid_text(v) for v in values):
            continue
        desktop, name, session = values
        path = row.get("path")
        if path != "" and not (
            isinstance(path, str) and path.startswith("/") and _valid_text(path) and path.isprintable()
        ):
            continue
        if DISPLAY_ID.fullmatch(session) and session not in seen:
            seen.add(session)
            project = Target(target.destination, target.port, path)
            windows.append(RemoteSession(desktop, name, session, project))
    return windows


@dataclass
class Tunnel:
    process: subprocess.Popen[bytes]
    stream: socket.socket
    control: str = ""
    menus: bool = False

    def stop(self) -> None:
        self.stream.close()
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait()
        if self.control:
            Path(self.control).unlink(missing_ok=True)


def open_tunnel(command: list[str], control: str = "") -> Tunnel:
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
    return Tunnel(process, stream, control)


def menus(target: Target, session: str, control: str) -> Tunnel | None:
    """A stream of menu requests and replies, if the remote application has menus."""
    tunnel = open_tunnel(target.ssh(control=control))
    try:
        tunnel.stream.settimeout(15)
        tunnel.stream.sendall(json.dumps(dict(op="menus", session=session)).encode() + b"\n")
        with tunnel.stream.makefile("rb", buffering=0) as reader:
            if response(reader.readline(4096))["status"] == "ready":
                tunnel.stream.settimeout(None)
                return tunnel
    except BaseException:
        tunnel.stop()
        raise
    tunnel.stop()
    return None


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


def attach(
    target: Target,
    session: str,
    local: str = "",
    lookup: Lookup | None = None,
    *,
    desktop: str | None = None,
) -> Tunnel | None:
    """Only an explicit 'gone' ends a viewer. EOF and SSH failures are inconclusive."""
    message = dict(op="attach", session=session)
    if desktop:
        message.update(op="start", key=session, desktop=desktop, path=target.path, attach="1")
    elif lookup:
        message.update(check=lookup.op, key=lookup.key)
    control = ""
    if local:
        control = str(Path(local).with_name(secrets.token_hex(8)))
        command = target.ssh(control=control, master=True)
        message["reports"] = "1"
    else:
        command = target.ssh()
    tunnel = open_tunnel(command, control)
    process, stream = tunnel.process, tunnel.stream
    try:
        stream.settimeout(15)
        stream.sendall(json.dumps(message).encode() + b"\n")
        # Never read ahead into the VNC greeting following the JSON line.
        with stream.makefile("rb", buffering=0) as reader:
            first = reader.readline(4096)
            if not first and desktop and process.wait(timeout=1) in (126, 127):
                raise Rejected("atowm-remote unavailable")
            reply = response(first)
            if desktop and reply["status"] == "ok":
                # An older helper launched the app and expects a separate attach.
                raise DisplayPending("Waiting for remote display")
            if local and reply["status"] == "reports":
                forward_reports(control, local, reply.get("socket"), session)
                reply = response(reader.readline(4096))
            status = reply["status"]
            if lookup:
                lookup.read(reply)
                if lookup.pending and status == "gone" and lookup.op == "start":
                    raise DisplayPending("Waiting for remote launch")
        if status == "ready":
            stream.settimeout(None)
            tunnel.menus = reply.get("menus") is True
            return tunnel
        if status != "gone":
            raise ValueError("Unexpected attachment response")
    except BaseException:
        tunnel.stop()
        raise
    tunnel.stop()
    return None
