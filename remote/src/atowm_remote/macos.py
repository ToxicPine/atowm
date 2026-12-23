"""The Mac's login session owns each display, like the systemd user manager on Linux.

Only processes in that session can reach macOS windows. An SSH login cannot, so
launchd starts the display there.
"""

from __future__ import annotations

import fcntl
import json
import os
import plistlib
import shutil
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

from atowm_common.cli import Parser

CONFIG = Path(__file__).with_name("macos.conf")
START_TIMEOUT = 10
# macOS clears files in /tmp that nobody touched for three days.
REFRESH = 12 * 60 * 60


def runtime() -> Path:
    """Where the displays live. macOS has no runtime directory of its own."""
    if "XDG_RUNTIME_DIR" in os.environ:
        directory = Path(os.environ["XDG_RUNTIME_DIR"])
    else:
        # The user's own temporary directory is too long a name for sockets.
        directory = Path(f"/tmp/atowm-{os.getuid()}")
        directory.mkdir(mode=0o700, exist_ok=True)
        attributes = directory.lstat()
        if not stat.S_ISDIR(attributes.st_mode) or attributes.st_uid != os.getuid():
            raise ValueError(f"{directory} belongs to somebody else")
        directory.chmod(0o700)
    for display in directory.glob("atowm-vnc-*"):
        if ended(display):
            remove(display)
    return directory


def ended(directory: Path) -> bool:
    """Whether a crash or a restart left this behind."""
    try:
        with (directory / "owner").open("rb") as owner:
            fcntl.flock(owner, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except OSError:
        return False  # Still starting, or still running.
    return True


def service(directory: Path) -> str:
    return f"gui/{os.getuid()}/io.github.toxicpine.{directory.name}"


def remove(directory: Path) -> None:
    shutil.rmtree(directory, ignore_errors=True)
    # This ends every process of the display, the caller included.
    subprocess.run(["launchctl", "bootout", service(directory)], capture_output=True)


def failure(directory: Path) -> str:
    """The display's own explanation, if it stopped before showing anything."""
    status = subprocess.run(
        ["launchctl", "list", service(directory).rpartition("/")[2]], capture_output=True, text=True
    )
    if '"PID"' in status.stdout:
        return ""
    try:
        lines = (directory / "log").read_text(errors="replace").splitlines()
    except OSError:
        return ""
    for line in reversed(lines):
        try:
            return str(json.loads(line)["error"])
        except (ValueError, KeyError, TypeError):
            continue
    return "The display ended before it was ready."


def start(directory: Path, cwd: Path, environment: dict[str, str]) -> None:
    directory.mkdir(mode=0o700)
    domain, _, label = service(directory).rpartition("/")
    job = directory / "job.plist"
    job.write_bytes(
        plistlib.dumps(
            dict(
                Label=label,
                ProgramArguments=[
                    shutil.which("wawona-app") or "wawona-app",
                    "--session",
                    "--",
                    shutil.which("atowm-remote-display") or "atowm-remote-display",
                    str(directory),
                ],
                EnvironmentVariables=dict(
                    environment,
                    LANG=os.environ.get("LANG", "C.UTF-8"),
                    RUNTIME_DIRECTORY=str(directory),
                    XDG_RUNTIME_DIR=str(directory),
                    # Copy with Alt+C, like everywhere else in atowm.
                    WAWONA_MODIFIERS="pc",
                ),
                WorkingDirectory=str(cwd),
                StandardErrorPath=str(directory / "log"),
                ProcessType="Interactive",
                RunAtLoad=True,
            )
        )
    )
    started = subprocess.run(
        ["launchctl", "bootstrap", domain, str(job)], capture_output=True, text=True
    )
    if started.returncode:
        shutil.rmtree(directory, ignore_errors=True)
        if subprocess.run(["launchctl", "print", domain], capture_output=True).returncode:
            raise ValueError("Log in on the Mac's own screen first. macOS only shows windows there.")
        raise ValueError(f"macOS could not start the display · {started.stderr.strip()[:512]}")
    deadline = time.monotonic() + START_TIMEOUT
    while not (directory / "app.json").exists() and time.monotonic() < deadline:
        time.sleep(0.2)
        if directory.is_dir() and (error := failure(directory)):
            remove(directory)
            raise ValueError(error)


def display() -> None:
    """Own one display from its first process to its last."""
    parser = Parser(description="Run one application display inside the macOS login session.")
    parser.add_argument("directory", type=Path)
    directory = parser.parse_args().directory
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    # Lock before publishing the name, so that nobody mistakes it for a leftover.
    with (directory / "owner.new").open("wb") as owner:
        fcntl.flock(owner, fcntl.LOCK_EX)
        (directory / "owner.new").rename(directory / "owner")
        compositor = subprocess.Popen(["sway", "-c", str(CONFIG)])
        try:
            while True:
                try:
                    compositor.wait(REFRESH)
                    break
                except subprocess.TimeoutExpired:
                    for file in directory.iterdir():
                        if file.is_file():
                            os.utime(file)
        finally:
            compositor.terminate()
            remove(directory)
