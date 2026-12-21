"""SSH endpoint. The user service, not the SSH login, owns each display."""

from __future__ import annotations

import json
import os
import re
import select
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

from atowm_common import sway
from atowm_common.desktop import GioUnix, command, description, installed, keywords


def application(desktop: str) -> GioUnix.DesktopAppInfo:
    # Resolve a visible ID here, even if the client previously looked it up.
    for app in installed(False):
        if app.get_id() == desktop:
            return app
    raise ValueError("This application is no longer available on the remote host")


def catalogue(runtime: Path, path: str) -> list[dict[str, str]]:
    apps = [
        dict(
            desktop=app.get_id() or "",
            name=app.get_display_name(),
            detail=description(app),
            search=keywords(app),
        )
        for app in installed(False)
        if app.get_id()
    ]
    # A new workspace on the same host/path can recover a detached session.
    for file in runtime.glob("atowm-vnc-*/app.json"):
        try:
            saved = json.loads(file.read_bytes())
        except (OSError, ValueError):
            continue  # A disappeared or damaged record must not hide other apps.
        if not isinstance(saved, dict) or not all(
            isinstance(saved.get(key), str) for key in ("name", "desktop", "path")
        ):
            continue
        if saved["path"] == path:
            session = file.parent.name.removeprefix("atowm-vnc-")
            apps.append(
                dict(
                    desktop=saved["desktop"],
                    name=saved["name"],
                    detail=f"{saved['name']} · {session[:8]}",
                    session=session,
                    search=f"reconnect {saved['name']} {session}",
                )
            )
    return apps


def start(directory: Path, desktop: str, path: str) -> None:
    application(desktop)
    cwd = Path(path) if path else Path.home()
    if not cwd.is_absolute() or not cwd.is_dir():
        raise ValueError("Remote project directory unavailable")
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
            "--setenv=PATH",
            "--setenv=XDG_DATA_DIRS",
            f"--setenv=ATOWM_DESKTOP={desktop}",
            f"--setenv=ATOWM_SOCKET={directory / 'reports'}",
            "--setenv=ATOWM_TOKEN=remote",
            f"--setenv=ATOWM_PROJECT={path}",
            "--setenv=WLR_BACKENDS=headless",
            "--setenv=WLR_RENDERER=pixman",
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
    )


def handle(message: dict[str, str]) -> dict[str, object]:
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    op = message["op"]
    if op == "list":
        return dict(status="ok", apps=catalogue(runtime, message["path"]))
    session = message["session"]
    if not re.fullmatch("[0-9a-f]{32}", session):
        raise ValueError("Invalid display ID")
    directory = runtime / f"atowm-vnc-{session}"
    if op == "start":
        start(directory, message["desktop"], message["path"])
        return dict(status="ok")
    if not directory.is_dir():
        return dict(status="gone")
    if op == "close":
        # Target the current leaf once, never the compositor or a whole subtree.
        os.environ["SWAYSOCK"] = str(directory / "ipc")
        focused = next((w for w in sway.windows(sway.query("get_tree")) if w.get("focused")), None)
        if not focused:
            raise ValueError("No focused remote window")
        sway.command(f"[con_id={focused['id']}] kill")
        return dict(status="ok")
    if op == "attach":
        if message.get("reports") == "1":
            # sshd leaves a stale socket when a connection dies. Rebind the
            # same name in the unit's private directory for the next viewer.
            reports = directory / "reports"
            reports.unlink(missing_ok=True)
            print(json.dumps(dict(status="reports", socket=str(reports))), flush=True)
        endpoint = directory / "vnc"
        for _ in range(100):
            if endpoint.is_socket():
                break
            if not directory.is_dir():
                return dict(status="gone")
            time.sleep(0.1)
        else:
            raise ValueError("Waiting for remote display")
        print(json.dumps(dict(status="ready")), flush=True)
        os.execlp("socat", "socat", "STDIO", f"UNIX-CONNECT:{endpoint}")
    raise ValueError("Unknown remote operation")


def serve() -> None:
    try:
        message = json.loads(sys.stdin.buffer.readline(65536))
        if not isinstance(message, dict) or not all(isinstance(v, str) for v in message.values()):
            raise ValueError("Invalid remote request")
        reply = handle(message)
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        reply = dict(status="error", error=str(error))
    print(json.dumps(reply), flush=True)


def caption(windows: list[sway.Node], fallback: str) -> str:
    name = next((w.get("name") for w in windows if w.get("focused")), None)
    # WayVNC's desktop-name control field holds 256 bytes including the NUL.
    title = " ".join((name or "").split()) or fallback
    return title.encode()[:255].decode(errors="ignore")


def rename(control: Path, title: str) -> bool:
    # Use WayVNC's local JSON control socket so frequent title changes don't
    # spawn a CLI process or put arbitrary window titles on a command line.
    change = dict(method="set-desktop-name", params={"desktop-name": title}, id=1)
    try:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(0.5)
            client.connect(str(control))
            client.sendall(json.dumps(change).encode())
            return json.loads(client.recv(1024))["code"] == 0
    except (OSError, ValueError, KeyError):
        return False  # Retry after startup or a server restart.


def host() -> None:
    """Run inside the new Sway. Track its actual windows, including forked apps."""
    directory = Path(os.environ["RUNTIME_DIRECTORY"])
    desktop = os.environ["ATOWM_DESKTOP"]
    app = application(desktop)
    (directory / "ipc").symlink_to(os.environ["SWAYSOCK"])
    info = dict(desktop=desktop, name=app.get_display_name(), path=os.environ["ATOWM_PROJECT"])
    pending = directory / "pending"
    pending.write_text(json.dumps(info))
    pending.rename(directory / "app.json")
    events = subprocess.Popen(
        ["swaymsg", "-m", "-r", "-t", "subscribe", '["window"]'], stdout=subprocess.PIPE
    )
    assert events.stdout
    child = None
    if app.get_commandline():
        child = subprocess.Popen(command(app), cwd=app.get_string("Path") or None)
    else:
        app.launch([], None)

    # Allow slow starts and short gaps between a splash screen and the main
    # window. Re-check the tree on events instead of relying on a launcher PID.
    deadline = time.monotonic() + 45
    server = None
    title = info["name"]
    sent = None
    next_query = restart = 0.0
    while True:
        if child and child.poll() and server is None:
            return
        if (
            not deadline
            and time.monotonic() >= restart
            and (server is None or server.poll() is not None)
        ):
            (directory / "vnc").unlink(missing_ok=True)
            (directory / "control").unlink(missing_ok=True)
            server = subprocess.Popen(
                [
                    "wayvnc",
                    "-n",
                    info["name"],
                    "-C",
                    "/dev/null",
                    "-S",
                    str(directory / "control"),
                    f"unix:{directory / 'vnc'}",
                ]
            )
            restart = time.monotonic() + 1
            sent = info["name"]
        if server and title != sent and rename(directory / "control", title):
            sent = title
        if select.select([events.stdout], [], [], 1)[0]:
            # Coalesce animated titles before forking to read the current tree.
            if (delay := next_query - time.monotonic()) > 0:
                time.sleep(delay)
            if not os.read(events.stdout.fileno(), 65536):
                return
        elif not deadline:
            continue
        next_query = time.monotonic() + 0.15
        windows = sway.windows(sway.query("get_tree"))
        if windows:
            title = caption(windows, info["name"])
            deadline = 0
        elif not deadline:
            deadline = time.monotonic() + 1.5
        elif time.monotonic() >= deadline:
            return
