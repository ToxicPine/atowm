"""Keep the local Kitty window for exactly one interactive SSH session and its retries."""

import os
import select
import subprocess
import sys
import termios
import time
import tty
from contextlib import nullcontext

from atowm_viewer import Target
from atowm_viewer.client import ssh_environment
from atowm_viewer.reports import reports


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
        termios.tcsetattr(fd, termios.TCSAFLUSH, saved)


def run(target: Target, *, project_shell: bool) -> None:
    host = target.destination
    if target.port:
        host += f" · port {target.port}"
    delay = 0
    with reports() if project_shell else nullcontext("") as local:
        while True:
            # Each attempt gets a new SSH process and forwarding socket. The
            # local controller grant belongs to Kitty and survives retries.
            argv = target.terminal(local) if project_shell else target.ssh_args(terminal=True)
            print(f"\033]133;C\007\033]2;SSH · {host}\007", end="", flush=True)
            started = time.monotonic()
            status = subprocess.run(argv, env=ssh_environment()).returncode
            if status <= 0:
                return
            if status != 255:
                if not project_shell:
                    return
                print("\nProject shell exited.  [Enter] Plain SSH login   [Q] Close", flush=True)
                if choose("") == "q":
                    return
                project_shell = False
                delay = 0
                continue

            # A lost full-screen program can leave the alternate screen active
            # and the cursor hidden. Return to a readable local prompt.
            print(f"\033[?1049l\033[0m\033[?25h\033]2;Disconnected · {host}\007")
            print(f"\033[1;33mSSH disconnected\033[0m  {host}")
            if delay:
                if time.monotonic() - started >= 30:
                    delay = 2
                print(f"Retrying in {delay}s.  [Enter] Retry now   [P] Pause   [Q] Close", flush=True)
                action = choose("p", delay)
                delay = min(delay * 2, 15)
                if action == "p":
                    delay = 0
                elif action == "q":
                    return
                else:
                    continue
            print("Reconnecting opens a new shell.")
            print("[Enter] Reconnect   [A] Keep trying   [Q] Close", flush=True)
            action = choose("a")
            if action == "q":
                return
            if action == "a":
                delay = 2
