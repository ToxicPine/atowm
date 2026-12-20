"""One application surface = one headless compositor, seat and private RFB socket."""

import base64
import json
import os
import signal
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from atowm.scopes.protocol import Request

CONFIG = """xwayland disable
default_border none
focus_follows_mouse no
output * mode 1024x720
output * bg #16191c solid_color
seat seat0 fallback true
"""
WINDOW_OPERATIONS = (
    "focus",
    "kill",
    "fullscreen toggle",
    "floating toggle",
    "move left",
    "move right",
    "move up",
    "move down",
    "split h",
    "split v",
    "layout tabbed",
    "layout toggle split",
)


class Desktop:
    def __init__(self, base: Path, cwd: str, command: list[str], variables: dict[str, str]) -> None:
        self.tmp = tempfile.TemporaryDirectory(dir=base, prefix="d")
        self.path = Path(self.tmp.name)
        self.rfb = self.path / "rfb"
        self.cwd, self.command = cwd, command
        self.variables = variables
        self.processes: list[subprocess.Popen[bytes]] = []
        self.stopped = threading.Event()
        self.ready = False
        self.lock = threading.Lock()
        self.io = threading.Lock()

    def _spawn(self, command: list[str], env: dict[str, str]) -> subprocess.Popen[bytes]:
        with self.lock:
            if self.stopped.is_set():
                raise RuntimeError("Tab closed")
            # GDK can exit directly on host display loss, bypassing Python
            # cleanup. Ask Linux to terminate each child in that case too.
            p = subprocess.Popen(
                ["setpriv", "--pdeathsig", "TERM", "--", *command],
                cwd=self.cwd,
                env=env,
                start_new_session=True,
                stdin=subprocess.DEVNULL,
            )
            self.processes.append(p)
            return p

    def _wait(self, process: subprocess.Popen[bytes], pattern: str) -> str:
        assert isinstance(process.args, list)
        for _ in range(250):
            if self.stopped.is_set() or process.poll() is not None:
                raise RuntimeError(f"{process.args[4]} stopped during startup")
            for path in self.path.glob(pattern):
                if path.is_socket():
                    return str(path)
            time.sleep(0.02)
        raise RuntimeError(f"Timed out waiting for {process.args[4]}")

    def start(self) -> None:
        config = self.path / "config"
        config.write_text(CONFIG)
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("ATOWM_", "WLR_"))
            and k not in ("WAYLAND_DISPLAY", "WAYLAND_SOCKET", "SWAYSOCK", "I3SOCK", "DISPLAY")
        }
        sway = self._spawn(
            ["sway", "-c", str(config)],
            dict(
                env,
                WLR_BACKENDS="headless",
                WLR_RENDERER="pixman",
                WLR_HEADLESS_OUTPUTS="1",
                WLR_LIBINPUT_NO_DEVICES="1",
                XDG_RUNTIME_DIR=str(self.path),
            ),
        )
        env["SWAYSOCK"] = self._wait(sway, "sway-ipc.*.sock")
        env["WAYLAND_DISPLAY"] = self._wait(sway, "wayland-*")
        self.env = env
        vnc = self._spawn(
            ["wayvnc", "-C", "/dev/null", "-S", str(self.path / "ctl"), "-f", "60", f"unix:{self.rfb}"],
            env,
        )
        self._wait(vnc, "rfb")
        self.ready = True
        self.app = self._spawn(self.command, dict(env, **self.variables))

    def stop(self) -> None:
        with self.lock:
            if self.stopped.is_set():
                return
            self.stopped.set()
            self.ready = False
            for p in reversed(self.processes):
                if p.poll() is None:
                    try:
                        os.killpg(p.pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                # Let clients disconnect before stopping their compositor.
                try:
                    p.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()
            self.tmp.cleanup()

    def _run(self, *argv: str) -> bytes:
        p = subprocess.run(argv, env=self.env, capture_output=True, timeout=15)
        if p.returncode:
            raise ValueError((p.stderr or p.stdout).decode(errors="replace").strip() or "Command failed")
        return p.stdout

    def resize(self, width: int, height: int) -> None:
        with self.io:
            if self.ready and not self.stopped.is_set():
                self._run("swaymsg", f"output HEADLESS-1 mode {width}x{height}")

    def operate(self, req: Request) -> object:
        with self.io:
            if not self.ready or self.stopped.is_set():
                raise ValueError("Display is unavailable")
            op = req["op"]
            if op == "windows":
                return json.loads(self._run("swaymsg", "-r", "-t", "get_tree"))
            if op == "capture":
                return base64.b64encode(self._run("grim", "-")).decode()
            if op == "type":
                self._run("wtype", "--", req["text"])
            elif op == "key":
                args = []
                for modifier in req["mod"]:
                    args.extend(["-M", modifier])
                self._run("wtype", *args, "-k", req["key"])
            elif op == "click":
                x, y, button = int(req["x"]), int(req["y"]), int(req["button"])
                if min(x, y) < 0 or button not in (1, 2, 3):
                    raise ValueError("Invalid pointer coordinates or button")
                self._run(
                    "swaymsg",
                    f"seat seat0 cursor set {x} {y}; "
                    f"seat seat0 cursor press button{button}; seat seat0 cursor release button{button}",
                )
            elif op == "wm" and req["action"] in WINDOW_OPERATIONS:
                self._run("swaymsg", f"[con_id={int(req['window'])}] {req['action']}")
            else:
                raise ValueError("Unsupported desktop operation")
