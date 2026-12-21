"""Keep the local Kitty window for exactly one interactive SSH session and its retries."""

import os
import secrets
import select
import signal
import subprocess
import sys
import tempfile
import termios
import time
import tty
from contextlib import nullcontext, suppress
from dataclasses import dataclass
from types import FrameType
from typing import Literal

from atowm_viewer import Target, zmx
from atowm_viewer.client import ssh_environment
from atowm_viewer.reports import reports


class Closed(BaseException):
    """Kitty closed the PTY, or the user chose Close at the retry prompt."""


def hangup(signum: int, frame: FrameType | None) -> None:
    # Kitty signals the process group and the kernel may also signal the
    # controlling process when the PTY disappears. Handle the close once.
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    raise Closed


def choose(keys: str, delay: int = 0) -> str:
    """Accept one key, discarding typeahead left by the previous remote shell."""
    fd = sys.stdin.fileno()
    if not os.isatty(fd):
        return "q"
    saved = tty.setcbreak(fd)
    try:
        # Kitty's normal shell integration distinguishes an idle prompt from
        # a running command when deciding whether to confirm a window close.
        print("\033]133;D\007\033]133;A\007", end="", flush=True)
        deadline = time.monotonic() + delay
        while True:
            timeout = max(0.0, deadline - time.monotonic()) if delay else None
            if not select.select([fd], [], [], timeout)[0]:
                return "retry"
            key = os.read(fd, 1).decode("ascii", errors="replace").lower()
            if key in ("", "q", "\x04"):
                return "q"
            if key in ("\r", "\n"):
                return "enter"
            if key in keys:
                return key
    finally:
        with suppress(termios.error):  # The PTY may already be gone.
            termios.tcsetattr(fd, termios.TCSAFLUSH, saved)


@dataclass
class Login:
    target: Target
    project: bool
    session: str = ""
    mode: Literal["unknown", "zmx", "missing", "plain"] = "unknown"

    def connect(self, local: str) -> int:
        if self.mode in ("missing", "plain"):
            return self.interactive(local)

        # Keep the authenticated master available for a close even if Kitty
        # hangs up the interactive SSH client. Each retry owns a fresh socket.
        with tempfile.TemporaryDirectory(prefix="atowm-") as folder:
            control = folder + "/ssh"
            try:
                if self.mode == "unknown":
                    status = self.probe(control)
                    if status < 0 or status == 255:
                        return status
                    if status == 41:
                        self.mode = "zmx"
                        zmx.flush(self.target, control)
                        self.session = "atowm-" + secrets.token_hex(8)
                    else:
                        self.mode = "missing" if status == 42 else "plain"
                    return self.interactive(local, control)
                return self.interactive(local, control, master=True)
            except Closed:
                if self.session:
                    zmx.close(self.target, self.session, control)
                return 0
            finally:
                if os.path.exists(control):
                    subprocess.run(
                        ["ssh", "-S", control, "-O", "exit", "--", self.target.destination],
                        env=ssh_environment(),
                        stderr=subprocess.DEVNULL,
                    )

    def probe(self, control: str) -> int:
        args = self.target.ssh_args(terminal=True, control=control, probe=True)
        args[1:1] = ["-n", "-M", "-oControlPersist=5", "-oRemoteCommand=none"]
        args.append("sh -c 'if command -v zmx >/dev/null; then exit 41; else exit 42; fi'")
        return subprocess.run(args, stdout=subprocess.DEVNULL, env=ssh_environment()).returncode

    def interactive(self, local: str, control: str = "none", *, master: bool = False) -> int:
        if self.project or self.session:
            argv = self.target.terminal(local, control=control, session=self.session)
        else:
            argv = self.target.ssh_args(terminal=True, control=control)
        if master:
            argv[1:1] = ["-M", "-oControlPersist=5"]
        if control != "none":
            # Avoid printing the mux client's routine "Shared connection
            # closed" on top of the last prompt when a transport drops.
            argv[1:1] = ["-oLogLevel=ERROR"]
        return subprocess.run(argv, env=ssh_environment()).returncode

    def explain(self) -> None:
        if self.session:
            print(f"Reconnecting resumes zmx session {self.session} if it’s still running.")
        elif self.mode == "missing":
            print(
                "\033[1;33mWarning\033[0m  zmx wasn’t found on the server. Reconnecting opens a new shell."
            )
        elif self.mode == "plain":
            print("\033[1;33mWarning\033[0m  Plain SSH login. Reconnecting opens a new shell.")


def run(target: Target, *, project_shell: bool) -> None:
    login = Login(target, project_shell)
    previous = signal.signal(signal.SIGHUP, hangup)
    try:
        with reports() if project_shell else nullcontext("") as local:
            interact(login, local)
    except Closed:
        if login.session:
            zmx.close(target, login.session)
    finally:
        signal.signal(signal.SIGHUP, previous)


def interact(login: Login, local: str) -> None:
    host = login.target.destination
    if login.target.port:
        host += f" · port {login.target.port}"
    delay = 0
    while True:
        print(f"\033]133;C\007\033]2;SSH · {host}\007", end="", flush=True)
        started = time.monotonic()
        status = login.connect(local)
        if status <= 0:
            return
        if status != 255:
            if not login.project and not login.session:
                return
            print("\nProject shell exited.  [Enter] Plain SSH login   [Q] Close", flush=True)
            if choose("") == "q":
                raise Closed
            login.project = False
            login.session = ""
            login.mode = "plain"
            delay = 0
            continue
        # A lost full-screen program can leave the alternate screen active
        # and the cursor hidden. Return to a readable local prompt.
        print(f"\033[?1049l\033[0m\033[?25h\033]2;Disconnected · {host}\007")
        print(f"\033[1;33mSSH disconnected\033[0m  {host}")
        login.explain()
        if delay:
            if time.monotonic() - started >= 30:
                delay = 2
            print(f"Retrying in {delay}s.  [Enter] Retry now   [P] Pause   [Q] Close", flush=True)
            action = choose("p", delay)
            delay = min(delay * 2, 15)
            if action == "p":
                delay = 0
            elif action == "q":
                raise Closed
            else:
                continue
        print("[Enter] Reconnect   [A] Keep trying   [Q] Close", flush=True)
        action = choose("a")
        if action == "q":
            raise Closed
        if action == "a":
            delay = 2
