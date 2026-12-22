"""SSH endpoint. The user service, not the SSH login, owns each display."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable
from functools import partial
from pathlib import Path

from atowm_common import sway
from atowm_common.desktop import Application, GLib, description, installed, keywords
from atowm_common.projects import DirectoryError, check_directory
from atowm_common.protocol import DISPLAY_ID, OutcomeUnknown

from atowm_remote import macos, receipts
from atowm_remote.receipts import Reply


def application(desktop: str) -> Application:
    # Resolve a visible ID here, even if the client previously looked it up.
    for app in installed(False):
        if app.get_id() == desktop:
            return app
    raise ValueError("This application is no longer available.")


def catalogue() -> list[dict[str, str]]:
    try:
        from atowm_remote.icons import Artwork

        artwork = Artwork()
    except (ImportError, ValueError, GLib.Error):
        artwork = None  # Hosts without the GTK typelibs can still serve the menu.
    return [
        dict(
            desktop=app.get_id() or "",
            name=app.get_display_name(),
            detail=description(app),
            search=keywords(app),
            icon=source.key if artwork and (source := artwork.lookup(app)) else "",
        )
        for app in installed(False)
        if app.get_id()
    ]


def sessions(runtime: Path, path: str | None) -> list[dict[str, str]]:
    windows = []
    for file in runtime.glob("atowm-vnc-*/app.json"):
        try:
            saved = json.loads(file.read_bytes())
        except (OSError, ValueError):
            continue  # Skip a display that ended during the lookup.
        if not isinstance(saved, dict) or not all(
            isinstance(saved.get(key), str) for key in ("name", "desktop", "path")
        ):
            continue
        if path is not None and saved["path"] != path:
            continue
        session = file.parent.name.removeprefix("atowm-vnc-")
        row = dict(desktop=saved["desktop"], name=saved["name"], session=session)
        if path is None:
            row["path"] = saved["path"]
        windows.append(row)
    return windows


def project_directory(path: str) -> Path:
    cwd = Path(path) if path else Path.home()
    if not cwd.is_absolute():
        raise ValueError("Use an absolute remote directory")
    check_directory(cwd)
    return cwd


def start(directory: Path, desktop: str, path: str) -> None:
    cwd = project_directory(path)
    application(desktop)
    environment = dict(
        PATH=os.environ["PATH"],
        XDG_DATA_DIRS=os.environ["XDG_DATA_DIRS"],
        ATOWM_DESKTOP=desktop,
        ATOWM_SOCKET=str(directory / "reports"),
        ATOWM_TOKEN="remote",
        ATOWM_PROJECT=path,
        WLR_BACKENDS="headless",
        WLR_RENDERER="pixman",
    )
    if sys.platform == "darwin":
        macos.start(directory, cwd, environment)
        return
    # Type=exec waits for the private runtime directory to exist. The manager
    # removes it and all remaining children when the compositor exits.
    subprocess.run(
        [
            "systemd-run",
            "--user",
            "--quiet",
            "--collect",
            "--service-type=exec",
            "--expand-environment=no",
            f"--unit={directory.name}",
            f"--property=RuntimeDirectory={directory.name}",
            "--property=RuntimeDirectoryMode=0700",
            f"--working-directory={cwd}",
            *(f"--setenv={name}={value}" for name, value in environment.items()),
            f"--setenv=__EGL_VENDOR_LIBRARY_FILENAMES={os.environ['ATOWM_HEADLESS_EGL']}",
            "--setenv=LIBGL_ALWAYS_SOFTWARE=1",
            "--setenv=WLR_LIBINPUT_NO_DEVICES=1",
            "--",
            shutil.which("dbus-run-session") or "dbus-run-session",
            "--",
            "sway",
            "-c",
            str(Path(__file__).with_name("remote.conf")),
        ],
        check=True,
        stderr=subprocess.PIPE,
        text=True,
    )


def handle(message: dict[str, str]) -> dict[str, object]:
    op = message["op"]
    if op == "list":
        if message.get("check_only") == "1":
            project_directory(message["path"])
            return dict(status="ok")
        # GIO enumeration order can vary between SSH invocations. Include every
        # launcher field and icon revision, without opening the image files.
        apps = sorted(catalogue(), key=lambda row: row["desktop"])
        revision = hashlib.blake2s(json.dumps(apps).encode(), digest_size=16).hexdigest()
        if message.get("revision") == revision:
            return dict(status="ok", revision=revision)
        return dict(status="ok", revision=revision, apps=apps)
    if op == "icons":
        from atowm_remote.icons import fetch

        return dict(status="ok", icons=fetch(message["desktops"]))
    if sys.platform == "darwin":
        runtime = macos.runtime()
    elif not os.environ.get("XDG_RUNTIME_DIR"):
        raise ValueError("Remote user session unavailable. XDG_RUNTIME_DIR is unset.")
    else:
        runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    if op == "sessions":
        # A pathless project means the login directory. Only an explicit
        # device query includes sessions from every folder on this account.
        path = None if message.get("scope") == "device" else message["path"]
        return dict(status="ok", sessions=sessions(runtime, path))
    session = message["session"]
    if not DISPLAY_ID.fullmatch(session):
        raise ValueError("Invalid display ID")
    directory = runtime / f"atowm-vnc-{session}"
    if op in ("start", "close"):
        # Record just the mutation. The same launch can be followed by
        # attachment over this SSH stream or a different one.
        action = partial(mutate, directory, message)
        if "key" in message:
            reply = receipts.once(message, lambda: answer(action))
        else:
            reply = action()  # Older clients did not supply a key.
        if op == "start" and reply["status"] == "ok" and message.get("attach") == "1":
            return attach(directory, message)
        return reply
    if op == "receipt":
        return dict(status="ok", receipt=lookup(message))
    if op == "attach":
        return attach(directory, message)
    if op == "menus":
        return menus(directory)
    raise ValueError("Unknown remote operation")


def menus(directory: Path) -> Reply:
    # macOS keeps menus outside the windows, so the picture lacks them.
    for endpoint in directory.glob("menu-*.sock"):
        print(json.dumps(dict(status="ready")), flush=True)
        os.execlp("socat", "socat", "STDIO", f"UNIX-CONNECT:{endpoint}")
    return dict(status="gone")


def attach(directory: Path, message: dict[str, str]) -> Reply:
    def attached(status: str) -> Reply:
        reply: Reply = dict(status=status)
        if "check" in message:
            reply["receipt"] = lookup(message)
        if status == "ready" and sys.platform == "darwin":
            reply["menus"] = True
        return reply

    if not directory.is_dir():
        return attached("gone")
    if message.get("reports") == "1":
        # sshd leaves a stale socket when a connection dies. Rebind the
        # same name in the unit's private directory for the next viewer.
        reports = directory / "reports"
        try:
            reports.unlink(missing_ok=True)
        except OSError:
            pass  # Reporting is optional, even on the initial attachment.
        else:
            print(json.dumps(dict(status="reports", socket=str(reports))), flush=True)
    endpoint = directory / "vnc"
    for _ in range(100):
        if endpoint.is_socket():
            break
        if not directory.is_dir():
            return attached("gone")
        time.sleep(0.1)
    else:
        return dict(status="pending", error="Waiting for remote display")
    print(json.dumps(attached("ready")), flush=True)
    os.execlp("socat", "socat", "STDIO", f"UNIX-CONNECT:{endpoint}")


def lookup(message: dict[str, str]) -> Reply:
    try:
        receipt = receipts.lookup(message["session"], message["check"], message["key"])
        # The initial attachment line also precedes the binary VNC greeting.
        # A long diagnostic must not exhaust the reader's 4 KiB line limit.
        if len(json.dumps(receipt)) > 3500:
            return dict(status="error", error="The host rejected the request.")
        return receipt
    except sqlite3.OperationalError as error:
        # A writer holding the database briefly can delay a lookup.
        if getattr(error, "sqlite_errorcode", None) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            return dict(status="pending")
        return dict(status="unknown")
    except (OSError, sqlite3.Error, ValueError):
        # Reading an old receipt must never prevent access to the display.
        return dict(status="unknown")


def mutate(directory: Path, message: dict[str, str]) -> Reply:
    if message["op"] == "start":
        start(directory, message["desktop"], message["path"])
        return dict(status="ok")
    if not directory.is_dir():
        return dict(status="gone")
    # Target the current leaf once, never the compositor or a whole subtree.
    sway.use(str(directory / "ipc"))
    windows = sway.windows(sway.query("get_tree"))
    focused = next((w for w in windows if w.get("focused")), None)
    if not focused:
        raise ValueError("No focused remote window")
    sway.edit(f"[con_id={focused['id']}] kill")
    return dict(status="ok", last_window=len(windows) == 1)


def answer(action: Callable[[], Reply]) -> Reply:
    try:
        return action()
    except OutcomeUnknown:
        return dict(status="unknown")
    except DirectoryError as error:
        return dict(status="error", summary=error.summary, error=str(error))
    except subprocess.CalledProcessError as error:
        # CalledProcessError includes the whole command and its environment flags.
        reason = (error.stderr or "").strip()[:512] or f"Exit status {error.returncode}"
        return dict(status="error", error=f"Remote command failed · {reason}")
    except (ValueError, KeyError, OSError, subprocess.SubprocessError, GLib.Error) as error:
        return dict(status="error", error=str(error))
    except sqlite3.Error as error:
        return dict(status="error", error=f"Could not reserve remote request · {error}")


def read_request() -> Reply:
    message = json.loads(sys.stdin.buffer.readline(65536))
    if not isinstance(message, dict) or not all(isinstance(v, str) for v in message.values()):
        raise ValueError("Invalid remote request")
    return handle(message)


def serve() -> None:
    print(json.dumps(answer(read_request)), flush=True)
