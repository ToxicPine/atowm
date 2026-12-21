"""Deliver terminal closes over this user's next SSH connection to the same host."""

import hashlib
import os
import subprocess
from pathlib import Path

from atowm_viewer import TERMINAL_SESSION, Target
from atowm_viewer.client import ssh_environment


def pending(target: Target) -> Path | None:
    runtime = os.getenv("XDG_RUNTIME_DIR")
    if not runtime:
        return None
    # Project directories share an SSH login. User, host and port must match.
    key = f"{target.destination}\0{target.port}".encode()
    return Path(runtime) / "atowm-zmx" / hashlib.sha256(key).hexdigest()


def _send(target: Target, session: str, control: str) -> bool:
    args = target.ssh_args(control=control)
    args[1:1] = ["-oRemoteCommand=none"]
    try:
        result = subprocess.run(
            [*args, f"sh -c 'zmx kill {session}'"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=ssh_environment(),
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    # A remote exit (including "session not found") confirms delivery.
    # Only a transport failure leaves a request to retry.
    return 0 <= result.returncode < 255


def close(target: Target, session: str, control: str = "none") -> None:
    if not TERMINAL_SESSION.fullmatch(session):
        raise ValueError("Invalid terminal session")
    if control != "none" and _send(target, session, control):
        return
    directory = pending(target)
    if directory:
        try:
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            (directory / session).touch(mode=0o600)
            return
        except OSError:
            pass
    # Standalone usage outside a desktop login has no runtime queue.
    if control == "none":
        _send(target, session, control)


def flush(target: Target, control: str) -> None:
    directory = pending(target)
    if not directory:
        return
    try:
        for entry in directory.iterdir():
            if TERMINAL_SESSION.fullmatch(entry.name):
                if not _send(target, entry.name, control):
                    break
                entry.unlink(missing_ok=True)
    except OSError:
        # Usually there is no queue. Cleanup must never block a login.
        pass
