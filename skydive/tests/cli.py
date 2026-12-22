"""Run against Waterfall's offline desktop on a disposable session bus and display."""

import concurrent.futures
import contextlib
import json
import os
import select
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

# Never address the provider on the caller's desktop.
if sys.argv[1:2] != ["--private-bus"]:
    os.execvp(
        "dbus-run-session",
        ["dbus-run-session", "--", sys.executable, __file__, "--private-bus", *sys.argv[1:]],
    )
CLI, FIXTURE = sys.argv[2:]
NO_SESSION = "No active Skydive session"
DISABLED = "Microphone disabled for this session. Enable it in preferences and reconnect."
OFFLINE = "Waterfall provider is not running"
MIC = ("mic mute", "mic unmute", "mic toggle", "mic status", "mute")


def run(command: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run([CLI, *command.split()], capture_output=True, timeout=6)


def check(command: str, output: str = "", *, error: str = "") -> None:
    result = run(command)
    if error:
        assert result.returncode == 1 and result.stdout == b"", result
        assert result.stderr.splitlines() == [result.stderr.rstrip(b"\n")], result
        assert json.loads(result.stderr) == {"error": error}, result
    else:
        assert result.returncode == 0 and result.stderr == b"", result
        assert result.stdout == (output + "\n" if output else "").encode(), result


def wait_for(phase: str) -> None:
    deadline = time.monotonic() + 6
    while True:
        result = run("status")
        if result.stdout == f"{phase}\n".encode():
            assert not result.stderr and result.returncode == 0
            return
        if time.monotonic() >= deadline:
            raise AssertionError(f"Expected {phase}, last status was {result}")
        time.sleep(0.03)


def action(method: str, *args: str) -> str:
    return subprocess.check_output(
        [
            "gdbus",
            "call",
            "--session",
            "--dest",
            "io.github.ToxicPine.Waterfall",
            "--object-path",
            "/io/github/ToxicPine/Waterfall",
            "--method",
            f"org.gtk.Actions.{method}",
            *args,
        ],
        text=True,
        timeout=5,
    )


def exercise_controller() -> None:
    action("Activate", "test-control", "[]", "{}")
    with subprocess.Popen(
        [CLI, "rpc"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    ) as rpc:

        def call(method: str, **params: object) -> dict:
            assert rpc.stdin and rpc.stdout
            request: dict[str, object] = {"jsonrpc": "2.0", "id": 1, "method": method}
            if params:
                request["params"] = params
            rpc.stdin.write(json.dumps(request).encode() + b"\n")
            rpc.stdin.flush()
            assert select.select([rpc.stdout], [], [], 5)[0], method
            return json.loads(rpc.stdout.readline())

        lease = call("control.acquire")["result"]["lease_id"]
        assert call("session.mute", lease_id=lease, muted=True)["result"]["kind"] == "ok"
        check("mic status", "muted")
        # An idempotent local mute still takes precedence over remote unmute.
        check("mic mute", "muted")
        assert call("session.mute", lease_id=lease, muted=False)["error"]["code"] == -32001
        check("mic unmute", "unmuted")
        check("command", error="End external control before opening the prompt")
        check("status", "sharing")
        check("stop")
        wait_for("idle")
        assert rpc.stdin and rpc.stderr
        rpc.stdin.close()
        assert rpc.wait(timeout=5) == 0 and rpc.stderr.read() == b""


@contextlib.contextmanager
def desktop(config: str) -> Iterator[None]:
    path = Path(os.environ["XDG_CONFIG_HOME"]) / "waterfall/config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(config)
    provider = subprocess.Popen([FIXTURE, "--ignored", "--exact", "desktop::offline::desktop"])
    try:
        yield
        assert path.read_text() == config
    finally:
        provider.terminate()
        provider.wait(timeout=5)


def exercise_auth(home: Path) -> None:
    codex = home / "auth.json"
    login = '{"tokens":{"access_token":"fixture","account_id":"demo"}}'
    with desktop("auto_connect = true\n"):
        wait_for("signed-out")
        # Exercise the real timer. No manual request may be needed to discover
        # the first login, and Connect on Launch must already be consumed.
        codex.write_text(login)
        wait_for("idle")
        check("start")
        wait_for("sharing")
        codex.write_text(login.replace("demo", "other"))
        check("recheck-auth")
        wait_for("idle")
        check("mic status", error=NO_SESSION)

        codex.unlink()
        action("Activate", "recheck-auth", "[]", "{}")
        wait_for("signed-out")
        codex.write_text("{broken")
        check("recheck-auth")
        wait_for("unavailable")
        codex.write_text(login)
        check("recheck-auth")
        wait_for("idle")

    # Waterfall's own sign-out must not silently adopt the remaining Codex login.
    local = home / "waterfall/auth.json"
    local.write_text('{"access_token":"local","account_id":"local"}')
    local.chmod(0o600)
    with desktop("auto_connect = false\n"):
        wait_for("idle")
        action("Activate", "signout", "[]", "{}")
        wait_for("signed-out")
        check("recheck-auth", error="Command unavailable while Skydive is signed-out")
        assert codex.read_text() == login


def exercise(enabled: bool) -> None:
    with desktop(f"mic = {str(enabled).lower()}\n"):
        wait_for("idle")
        if enabled:
            for command in MIC:
                check(command, error=NO_SESSION)
            for command in ("stop", "command"):
                check(command, error="Command unavailable while Skydive is idle")
        check("recheck-auth")
        check("start")
        wait_for("sharing")
        check("start", error="Command unavailable while Skydive is sharing")
        if enabled:
            check("mic status", "unmuted")
            for state, command in (("muted", "mic mute"), ("unmuted", "mic unmute")):
                check(command, state)
                check(command, state)
                check("mic status", state)
                assert f"'{state}'" in action("Describe", "mic")
            check("mic toggle", "muted")
            check("mute", "unmuted")
            # A client-side read followed by toggle would lose concurrent changes.
            with concurrent.futures.ThreadPoolExecutor(8) as pool:
                results = list(pool.map(run, ["mic toggle"] * 8))
            assert all(r.returncode == 0 and not r.stderr for r in results)
            assert sorted(r.stdout for r in results) == [b"muted\n"] * 4 + [b"unmuted\n"] * 4
            action("Activate", "mute", "[]", "{}")
            check("mic status", "muted")
        else:
            check("mic status", "disabled")
            assert "'disabled'" in action("Describe", "mic")
            for command in MIC:
                if command != "mic status":
                    check(command, error=DISABLED)
        check("stop")
        wait_for("idle")
        check("mic status", error=NO_SESSION)
        assert "'inactive'" in action("Describe", "mic")
        check("toggle")
        wait_for("sharing")
        check("mic status", "unmuted" if enabled else "disabled")
        if enabled:
            exercise_controller()
            check("start")
            wait_for("sharing")
        check("force-stop")
        wait_for("idle")


with tempfile.TemporaryDirectory() as tmp:
    home = Path(tmp)
    os.environ.update(
        HOME=tmp, CODEX_HOME=tmp, XDG_CONFIG_HOME=tmp, XDG_STATE_HOME=tmp, XDG_CONFIG_DIRS=tmp
    )
    os.environ.pop("WATERFALL_ACCESS_TOKEN", None)
    os.environ.pop("WATERFALL_ACCOUNT_ID", None)
    for command in (
        *MIC,
        "status",
        "start",
        "stop",
        "toggle",
        "force-stop",
        "command",
        "preferences",
        "recheck-auth",
        "rpc",
    ):
        check(command, error=OFFLINE)
    exercise_auth(home)
    exercise(True)
    exercise(False)
