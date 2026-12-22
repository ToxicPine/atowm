"""Deliver terminal closes over this user's next SSH connection to the same host."""

import hashlib
import os
import re
import subprocess
from itertools import batched
from pathlib import Path

from atowm_viewer import Target, ssh_environment

SESSION = re.compile("atowm-[0-9a-f]{16}")


def pending(target: Target) -> Path | None:
    runtime = os.getenv("XDG_RUNTIME_DIR")
    if not runtime:
        return None
    # Project directories share an SSH login. User, host and port must match.
    key = f"{target.destination}\0{target.port}".encode()
    return Path(runtime) / "atowm-zmx" / hashlib.sha256(key).hexdigest()


def _send(target: Target, control: str, *sessions: str) -> bool:
    # One SSH round trip even on hosts with single-session kill commands.
    # An already-ended session must not skip the remaining ones.
    commands = "; ".join(f"zmx kill {name}" for name in sessions)
    try:
        result = subprocess.run(
            target.ssh_args(control=control, command=f"sh -c '{commands}'"),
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
    if not SESSION.fullmatch(session):
        raise ValueError("Invalid terminal session")
    if control != "none" and _send(target, control, session):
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
        _send(target, control, session)


def flush(directory: Path | None, target: Target, control: str) -> bool:
    """Deliver a pending queue. Return False only when that failed and needs backoff."""
    if not directory:
        return True
    try:
        names = (entry.name for entry in directory.iterdir() if SESSION.fullmatch(entry.name))
        for batch in batched(names, 32):
            if not _send(target, control, *batch):
                return False
            for name in batch:
                (directory / name).unlink(missing_ok=True)
    except OSError:
        # Usually there is no queue. Cleanup must never block a login.
        pass
    return True
