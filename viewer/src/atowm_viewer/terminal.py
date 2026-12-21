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
from dataclasses import dataclass, field
from types import FrameType
from typing import Literal

from atowm_common.projects import DirectoryError, DirectoryIssue

from atowm_viewer import Target, ssh_environment, zmx
from atowm_viewer.project import ENTER_DIRECTORY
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


def command(
    target: Target, local: str = "", *, control: str = "none", session: str = "", master: bool = False
) -> list[str]:
    options = ["-M", "-oControlPersist=5"] if master else []
    if control != "none":
        # Suppress the mux client's routine "Shared connection closed".
        options.append("-oLogLevel=ERROR")
    remote = ""
    if local:
        remote = "/tmp/atowm-" + secrets.token_hex(16)
        options.extend(["-oExitOnForwardFailure=no", "-R", f"{remote}:{local}"])
    script = _shell_script(target.path, remote, session) if target.path or remote or session else None
    return target.ssh_args(*options, mode="interactive", control=control, command=script)


def _shell_script(path: str, remote: str, session: str) -> str:
    if session and not zmx.SESSION.fullmatch(session):
        raise ValueError("Invalid terminal session")
    # A remote command passes through the user's shell before sh.
    # Encode every byte, including quotes and shell metacharacters.
    encoded = "".join(f"\\0{byte:03o}" for byte in path.encode())
    script = 'dir=$(printf "%b" "$1")\n' + ENTER_DIRECTORY if path else ""
    if remote:
        # A resumed shell still has its original environment. Point that
        # address at this login's socket, even if the old sshd is alive.
        endpoint = remote
        link = cleanup = ""
        if session:
            endpoint = f"/tmp/{session}.reports"
            link = f" && ln -sfn {remote} {endpoint}"
            # An old attachment can finish after the next one has begun.
            cleanup = f'if [ "$(readlink {endpoint})" = {remote} ]; then rm -f {endpoint}; fi; '
        script = (
            f"cleanup() {{ {cleanup}rm -f {remote}; }}; trap cleanup EXIT; "
            f"if [ -S {remote} ] && chmod 600 {remote}{link}; then "
            f"export ATOWM_SOCKET={endpoint} ATOWM_TOKEN=remote; fi; " + script
        )
    if session:
        # Keep zmx failures separate from the directory check's exit codes.
        script += f"zmx attach {session} || exit 1"
    else:
        # Logging out can return the last command's failure status. Only a
        # failed shell invocation should offer a fallback after a successful cd.
        script += '"${SHELL:-sh}" -l; case $? in 126|127) exit 126;; esac'
    return f"sh -c '{script}' sh '{encoded}'"


@dataclass(frozen=True)
class Persistent:
    """One zmx session for this terminal, independent of its SSH connections."""

    name: str = field(default_factory=lambda: "atowm-" + secrets.token_hex(8))


@dataclass
class Login:
    target: Target
    project: bool
    mode: Literal["unknown", "missing", "plain"] | Persistent = "unknown"

    def close(self, control: str = "none") -> None:
        if isinstance(self.mode, Persistent):
            zmx.close(self.target, self.mode.name, control)

    def fallback(self) -> None:
        self.project = False
        self.mode = "plain"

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
                        zmx.flush(self.target, control)
                        self.mode = Persistent()
                    else:
                        self.mode = "missing" if status == 42 else "plain"
                    return self.interactive(local, control)
                return self.interactive(local, control, master=True)
            except (Closed, KeyboardInterrupt):
                self.close(control)
                return 0
            finally:
                if os.path.exists(control):
                    subprocess.run(
                        ["ssh", "-S", control, "-O", "exit", "--", self.target.destination],
                        env=ssh_environment(),
                        stderr=subprocess.DEVNULL,
                    )

    def probe(self, control: str) -> int:
        args = self.target.ssh_args(
            "-n",
            "-M",
            "-oControlPersist=5",
            mode="probe",
            control=control,
            command="sh -c 'if command -v zmx >/dev/null; then exit 41; else exit 42; fi'",
        )
        return subprocess.run(args, stdout=subprocess.DEVNULL, env=ssh_environment()).returncode

    def interactive(self, local: str, control: str = "none", *, master: bool = False) -> int:
        argv = command(
            self.target if self.project else self.target.endpoint,
            local if self.project else "",
            session=self.mode.name if isinstance(self.mode, Persistent) else "",
            control=control,
            master=master,
        )
        return subprocess.run(argv, env=ssh_environment()).returncode

    def explain(self) -> None:
        if isinstance(self.mode, Persistent):
            print(f"Reconnecting resumes zmx session {self.mode.name} if it’s still running.")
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
    except (Closed, KeyboardInterrupt):
        login.close()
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
            if not login.project and not isinstance(login.mode, Persistent):
                return
            if login.project and status in DirectoryIssue:
                print(f"\n{DirectoryError(DirectoryIssue(status), login.target.path)}")
                print("[R] Retry project   [Enter] Plain SSH login   [Q] Close", flush=True)
                action = choose("r")
                if action == "r":
                    delay = 0
                    continue
            else:
                print("\nProject shell exited.  [Enter] Plain SSH login   [Q] Close", flush=True)
                action = choose("")
            if action == "q":
                raise Closed
            login.fallback()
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
