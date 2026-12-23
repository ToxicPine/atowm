"""Keep the local Kitty window for exactly one interactive SSH session and its retries."""

import os
import secrets
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import termios
import time
import tty
from contextlib import nullcontext, suppress
from dataclasses import dataclass, field
from math import ceil
from types import FrameType
from typing import Literal

from atowm_common.projects import DirectoryError, DirectoryIssue
from atowm_tools.ipc import request

from atowm_viewer import Target, ssh_environment, zmx
from atowm_viewer.project import ENTER_DIRECTORY
from atowm_viewer.reports import reports

# Show the program's exit status inside the PTY. zmx only reports whether
# attach succeeded, and SSH reserves 255 for connection failures.
SAVED_COMMAND = r"""
env -- "$@"
status=$?
if [ "$status" -ne 0 ]; then
    printf "\nSaved command exited with status %s.\n\033[7;36m Enter \033[0m Close" "$status"
    IFS= read -r reply
fi
exit 0
"""


class Closed(BaseException):
    """Kitty closed the PTY, or the user chose Close at the retry prompt."""


def hangup(signum: int, frame: FrameType | None) -> None:
    # Kitty signals the process group and the kernel may also signal the
    # controlling process when the PTY disappears. Handle the close once.
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    raise Closed


def choose(*items: tuple[str, str], delay: int = 0) -> str:
    """Show only live shortcuts. Keep SSH's own diagnostics in scrollback."""
    fd = sys.stdin.fileno()
    if not os.isatty(fd):
        return "q"
    keys = {key.lower() for key, _ in items}
    items = (*items, ("Q", "Close"))
    width = sum(len(key) + len(label) + 6 for key, label in items) - 3
    gap = "   " if width <= shutil.get_terminal_size().columns else "\n"
    row = gap.join(f"\033[7;36m {key} \033[0m {label}" for key, label in items)
    if delay:
        row += "\n"
    # Discard typeahead before showing the choices, so a fast keypress counts.
    saved = tty.setcbreak(fd)
    try:
        # Kitty's normal shell integration distinguishes an idle prompt from
        # a running command when deciding whether to confirm a window close.
        print("\033]133;D\007\033]133;A\007\033[?25l" + row, end="", flush=True)
        deadline = time.monotonic() + delay
        while True:
            timeout = None
            if delay:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return "retry"
                seconds = ceil(remaining)
                print(f"\r\033[KTrying again in {seconds}s", end="", flush=True)
                timeout = remaining - (seconds - 1)
            if not select.select([fd], [], [], timeout)[0]:
                continue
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
        with suppress(OSError):
            print("\r\033[K" + "\033[A\033[K" * row.count("\n") + "\033[?25h", end="", flush=True)


def command(
    target: Target,
    local: str = "",
    *,
    control: str = "none",
    session: str = "",
    master: bool = False,
    program: tuple[str, ...] = (),
) -> list[str]:
    options = ["-M", "-oControlPersist=5"] if master else []
    if control != "none":
        # Suppress the mux client's routine "Shared connection closed".
        options.append("-oLogLevel=ERROR")
    remote = ""
    if local:
        remote = "/tmp/atowm-" + secrets.token_hex(16)
        options.extend(["-oExitOnForwardFailure=no", "-R", f"{remote}:{local}"])
    script = None
    if target.path or remote or session or program:
        script = _shell_script(target.path, remote, session, program)
    return target.ssh_args(*options, mode="interactive", control=control, command=script)


def _shell_script(path: str, remote: str, session: str, program: tuple[str, ...]) -> str:
    if session and not zmx.SESSION.fullmatch(session):
        raise ValueError("Invalid terminal session")

    # A remote command passes through the user's shell before sh.
    # Encode every byte, including quotes and shell metacharacters.
    def encode(value: str) -> str:
        return "'" + "".join(f"\\0{byte:03o}" for byte in value.encode()) + "'"

    if session and program:
        # A quick command can finish before zmx 1.0.2 attaches, which
        # makes a successful run look like a missing session.
        program = ("sh", "-c", "sleep 0.1\n" + SAVED_COMMAND, "sh", *program)
    encoded = " ".join(encode(value) for value in (path, *program))
    script = 'dir=$(printf "%b" "$1")\n' + ENTER_DIRECTORY if path else ""
    if remote:
        # A resumed shell still has its original environment. Point that
        # address at this login's socket, even if the old sshd is alive.
        endpoint = remote
        link = cleanup = ""
        if session:
            # The session name is visible in ps. Keep its stable link out
            # of the shared temporary directory between SSH connections.
            endpoint = f'"${{XDG_RUNTIME_DIR:-$HOME}}/.{session}.reports"'
            link = f" && ln -sfn {remote} {endpoint}"
            # An old attachment can finish after the next one has begun.
            cleanup = f'if [ "$(readlink {endpoint})" = {remote} ]; then rm -f {endpoint}; fi; '
        script = (
            f"cleanup() {{ {cleanup}rm -f {remote}; }}; trap cleanup EXIT; "
            f"if [ -S {remote} ] && chmod 600 {remote}{link}; then "
            f"export ATOWM_SOCKET={endpoint} ATOWM_TOKEN=remote; fi; " + script
        )
    if program:
        # Rebuild argv without eval. The trailing dot preserves final newlines
        # that command substitution would otherwise strip from each argument.
        script += """shift
for encoded do
    arg=$(printf "%b." "$encoded")
    shift
    set -- "$@" "${arg%.}"
done
"""
    if session:
        # Keep zmx failures separate from the directory check's exit codes.
        script += f"zmx attach {session}" + (' "$@"' if program else "") + " || exit 1"
    elif program:
        script += SAVED_COMMAND
    else:
        # Logging out can return the last command's failure status. Only a
        # failed shell invocation should offer a fallback after a successful cd.
        script += '"${SHELL:-sh}" -l; case $? in 126|127) exit 126;; esac'
    return f"sh -c '{script}' sh {encoded}"


@dataclass(frozen=True)
class Persistent:
    """One zmx session for this terminal, independent of its SSH connections."""

    name: str = field(default_factory=lambda: "atowm-" + secrets.token_hex(8))


@dataclass
class Login:
    target: Target
    project: bool
    program: tuple[str, ...] = ()
    mode: Literal["unknown", "missing", "plain"] | Persistent = "unknown"
    submitted: bool = False

    def close(self, control: str = "none") -> None:
        if isinstance(self.mode, Persistent):
            zmx.close(self.target, self.mode.name, control)

    def fallback(self) -> None:
        self.project = False
        self.program = ()
        self.submitted = False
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
                        zmx.flush(zmx.pending(self.target), self.target, control)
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
            program=() if self.submitted else self.program,
        )
        # A disconnect can lose the reply after the program has started. A
        # retry may attach to zmx or open a shell, but must never run it twice.
        status = subprocess.run(argv, env=ssh_environment()).returncode
        if self.program and status not in DirectoryIssue:
            self.submitted = True
        return status

    def explain(self) -> None:
        if isinstance(self.mode, Persistent):
            print("If your session is still running, zmx will bring back your open programs.")
            print("Closing this window asks the server to end that session.")
        elif self.mode in ("missing", "plain"):
            print("\033[1;33mWarning\033[0m  Reconnecting won’t bring back your open programs.")
            if self.mode == "missing":
                print("         This server can’t find zmx, so you’ll start a new session.")
            else:
                print("         A plain SSH login starts a new session each time.")


def run(target: Target, *, project_shell: bool, program: tuple[str, ...] = ()) -> None:
    login = Login(target, project_shell, program)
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
        started, previous_mode = time.monotonic(), login.mode
        status = login.connect(local)
        if status <= 0:
            return
        if not delay and local and login.program[:1] == ("atowm-take-action",):
            # This terminal opens in the background. A failed SSH connection
            # cannot forward the host's attention report for its retry prompt.
            with suppress(OSError, ValueError):
                request(dict(op="lock"), timeout=3)
                detail = (
                    f"Check the SSH connection to {host}."
                    if status == 255
                    else f"Check the terminal on {host}."
                )
                request(dict(op="attention", value=detail), timeout=3)
        if status != 255:
            if not login.project:
                if not isinstance(login.mode, Persistent):
                    return
                print("\nCould not open your zmx session.")
                action = choose(("Enter", "Log in without zmx"))
            elif status in DirectoryIssue:
                print(f"\n{DirectoryError(DirectoryIssue(status), login.target.path)}")
                action = choose(("R", "Try folder again"), ("Enter", "Log in without the project"))
                if action == "r":
                    delay = 0
                    continue
            else:
                print(
                    "\nCould not start the saved session."
                    if login.submitted
                    else "\nCould not open the project terminal."
                )
                action = choose(("Enter", "Log in without the project"))
            if action == "q":
                raise Closed
            login.fallback()
            delay = 0
            continue
        # A lost full-screen program can leave the alternate screen active
        # and the cursor hidden. Return to a readable local prompt.
        print(f"\033[?1049l\033[0m\033[?25h\033]2;Disconnected · {host}\007")
        # An offline first attempt may only discover zmx on a later retry.
        if not delay or login.mode != previous_mode or time.monotonic() - started >= 30:
            heading = "Couldn’t connect" if login.mode == "unknown" else "SSH disconnected"
            print(f"\033[1m{heading}\033[0m  ·  {host}")
            login.explain()
            if login.submitted:
                print("Your saved command may have started. It won’t run again automatically.")
            print()
            if delay:
                delay = 2
        if delay:
            action = choose(("Enter", "Retry now"), ("P", "Pause retries"), delay=delay)
            if action == "q":
                raise Closed
            if action != "p":
                delay = min(delay * 2, 15)
                continue
            delay = 0
            print("\033[1mThis terminal won’t reconnect on its own.\033[0m")
        action = choose(("Enter", "Retry now"), ("A", "Keep retrying"))
        if action == "q":
            raise Closed
        if action == "a":
            delay = 2
