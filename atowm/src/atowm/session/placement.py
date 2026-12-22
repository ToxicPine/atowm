"""One Sway reservation per anchored launch, independent of foreground routing."""

import contextlib
import os
import re
import secrets
import select
import signal
import socket
import subprocess
import sys
from concurrent.futures import Future
from pathlib import Path

from atowm_common.protocol import NotPlaced, OutcomeUnknown

from atowm.model import Task
from atowm.scopes.native import selector
from atowm.scopes.protocol import Request
from atowm.session import sway

# Darwin has no local sequenced packets. Each side sends one short message.
CHANNEL = socket.SOCK_STREAM if sys.platform == "darwin" else socket.SOCK_SEQPACKET


def first_reply(channel: socket.socket, process: subprocess.Popen[bytes], timeout: int) -> bool:
    """Wait for a reply or for the process to end. A reply wins a tie."""
    if sys.platform == "darwin":
        with contextlib.closing(select.kqueue()) as queue:
            watches = [
                select.kevent(channel, select.KQ_FILTER_READ),
                select.kevent(process.pid, select.KQ_FILTER_PROC, fflags=select.KQ_NOTE_EXIT),
            ]
            # A process that already ended is reported as an error event.
            events = queue.control(watches, len(watches), timeout)
            return any(event.filter == select.KQ_FILTER_READ for event in events)
    pidfd = os.pidfd_open(process.pid)
    try:
        poll = select.poll()
        poll.register(channel, select.POLLIN)
        poll.register(pidfd, select.POLLIN)
        return channel.fileno() in dict(poll.poll(timeout * 1000))
    finally:
        os.close(pidfd)


class Placement:
    def __init__(self, task: Task, req: Request, runtime: Path) -> None:
        self.task = task
        self.token = req.get("token")
        self.result: Future[dict[str, int]] = Future()
        mode = "tab" if req["op"] == "tab" else req["axis"]
        if mode not in ("tab", "horizontal", "vertical"):
            raise ValueError("Invalid native layout")
        self.fork = req.get("fork", False)
        lifetime = "fork" if self.fork else "direct"
        floating = "wait" if req.get("wait_for_tiled") else "strict"
        self.display = "atowm-" + secrets.token_hex(16)
        # Sway connects before acknowledging the command. Nothing starts if
        # the compositor lacks the extension or the anchor is no longer valid.
        # The broker and compositor share the user's private runtime directory.
        path = runtime / (self.display + ".ctl")
        with socket.socket(socket.AF_UNIX, CHANNEL) as listener:
            listener.bind(str(path))
            try:
                listener.listen(1)
                listener.settimeout(1)
                sway.command(
                    f"{selector(task, req['anchor'])} atowm_reserve {mode} {self.display} "
                    f"{lifetime} {floating}"
                )
                self.channel, _ = listener.accept()
            finally:
                path.unlink(missing_ok=True)

    def spawn(self, argv: list[str], env: dict[str, str]) -> subprocess.Popen[bytes]:
        # An X11 fallback bypasses the private Wayland listener altogether.
        for name in (
            "XDG_ACTIVATION_TOKEN",
            "DESKTOP_STARTUP_ID",
            "WAYLAND_SOCKET",
            "DISPLAY",
            "XAUTHORITY",
        ):
            env.pop(name, None)
        env["WAYLAND_DISPLAY"] = self.display
        self.process = subprocess.Popen(argv, cwd=self.task.cwd, start_new_session=True, env=env)
        return self.process

    def cancel(self) -> None:
        # Half-close only. Sway may already have committed and sent the ID.
        try:
            self.channel.shutdown(socket.SHUT_WR)
        except OSError:
            pass

    def _receive(self, process: subprocess.Popen[bytes]) -> str:
        # Only the direct mode treats an early launcher exit as cancellation.
        # Sway arbitrates a simultaneous map and enforces the same deadline
        # even when a detached child outlives its launcher.
        if self.fork:
            self.channel.settimeout(16)
        else:
            if not first_reply(self.channel, process, 16):
                self.cancel()
            self.channel.settimeout(4)
        packet = self.channel.recv(257)
        if len(packet) > 256:
            raise ValueError("Oversize placement reply")
        return packet.decode()

    def wait(self, process: subprocess.Popen[bytes]) -> None:
        try:
            reply = self._receive(process)
            if match := re.fullmatch(r"OK ([1-9][0-9]*) ([1-9][0-9]*)", reply):
                self.result.set_result({"pid": int(match[2]), "window": int(match[1])})
                return
            if not re.fullmatch(r"ERROR [^\r\n]+", reply):
                raise ValueError("Invalid placement reply")
        except (OSError, ValueError):
            self.result.set_exception(
                OutcomeUnknown("Lost placement reply. Inspect windows before retrying.")
            )
            return
        # Only a negative compositor acknowledgement authorizes teardown.
        # Signal the private process group while the leader is unreaped.
        try:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
        except OSError:
            pass
        self.result.set_exception(NotPlaced(reply.removeprefix("ERROR ")))

    def reap(self, process: subprocess.Popen[bytes]) -> None:
        if not self.fork or self.result.exception() is not None:
            self.channel.close()
            process.wait()
            return
        # Keep the non-owner grant until both the launcher and its last
        # bound client have exited. The launcher is often already gone.
        with self.channel:
            process.wait()
            try:
                self.channel.setblocking(True)
                self.channel.recv(1)
            except OSError:
                pass
