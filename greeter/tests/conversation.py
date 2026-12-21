"""Exercise the installed greeter against greetd's framed IPC on headless Wayland."""

import json
import os
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path


def send(conn: socket.socket, kind: str, **data: str) -> None:
    payload = json.dumps({"type": kind, **data}).encode()
    conn.sendall(struct.pack("<I", len(payload)) + payload)


def receive(conn: socket.socket, kind: str) -> dict[str, object]:
    (size,) = struct.unpack("<I", conn.recv(4, socket.MSG_WAITALL))
    assert size < 65536
    data: dict[str, object] = json.loads(conn.recv(size, socket.MSG_WAITALL))
    assert data["type"] == kind
    return data


def keys(*args: str) -> None:
    subprocess.run(["wtype", "-s", "150", *args, "-s", "100"], check=True)


def prompt(conn: socket.socket, kind: str, message: str) -> None:
    send(conn, "auth_message", auth_message_type=kind, auth_message=message)


def corner(region: str = "920,58 300x42") -> bytes:
    """Sample the toast area only, outside the credential form."""
    return subprocess.check_output(["grim", "-t", "ppm", "-g", region, "-"])


def exercise(conn: socket.socket) -> None:
    # Tab through Continue and the session selector to Restart. Cancelling
    # the confirmation must preserve the username and restore field focus.
    keys("-s", "600", "demo", "-k", "Tab", "-k", "Tab", "-k", "Tab", "-k", "space")
    keys("-k", "Escape")
    keys("-k", "Tab", "-k", "Return")
    assert receive(conn, "create_session")["username"] == "demo"
    prompt(conn, "secret", "Password")
    keys("test-input", "-k", "Return")
    assert receive(conn, "post_auth_message_response")["response"] == "test-input"
    background = corner()
    # Above the card, the vignette must attenuate all three channels equally.
    sample = "1216,16 1x1"
    original = corner(sample)[-3:]
    send(conn, "error", error_type="auth_error", description="Authentication failure")
    receive(conn, "cancel_session")
    send(conn, "success")
    time.sleep(0.4)
    assert corner() != background, "expected an error preview"
    shaded = corner(sample)[-3:]
    assert 0 < shaded[0] < original[0]
    scale = shaded[0] / original[0]
    assert all(abs(dim - channel * scale) <= 1 for channel, dim in zip(original, shaded)), (
        original,
        shaded,
    )
    # Only the inset six-pixel column changes as the ribs drain.
    meter = "901,41 6x72"
    frame = ("896,34 5x86", "907,34 5x86", "896,119 366x1")
    before = corner(meter)
    edges = [corner(region) for region in frame]
    time.sleep(0.55)
    assert [corner(region) for region in frame] == edges, "countdown crossed the frame"
    assert (corner(meter) != before) == (sys.argv[2] == "1"), "unexpected timer motion"
    keys("-k", "Return")
    receive(conn, "create_session")
    time.sleep(0.3)
    assert corner() == background, "preview remained visible after retry"
    prompt(conn, "secret", "Password")
    keys("discard", "-k", "Escape")
    receive(conn, "cancel_session")
    send(conn, "success")
    keys("-k", "F2", "-k", "Return")
    receive(conn, "create_session")
    for kind, message in [("info", "Touch your key"), ("error", "Try another finger")]:
        prompt(conn, kind, message)
        assert receive(conn, "post_auth_message_response").get("response") is None
    for kind, value in [("visible", "account"), ("secret", "123456")]:
        prompt(conn, kind, "Account" if kind == "visible" else "One-time code")
        keys(value, "-k", "Return")
        assert receive(conn, "post_auth_message_response")["response"] == value
    send(conn, "success")
    receive(conn, "start_session")
    send(conn, "error", error_type="error", description="Session unavailable")
    keys("-k", "Return")
    assert receive(conn, "create_session")["username"] == "demo"
    launch_session(conn, 1)


def launch_session(conn: socket.socket, index: int) -> None:
    send(conn, "success")
    launch = receive(conn, "start_session")
    command = launch["cmd"]
    assert isinstance(command, list) and len(command) == 1
    assert str(command[0]).endswith(f"/bin/atowm-session-{index}")
    environment = launch["env"]
    assert isinstance(environment, list) and "XDG_SESSION_TYPE=wayland" in environment
    assert f"ATOWM_LOGIN_ANIMATION={sys.argv[2]}" in environment
    send(conn, "success")


def main() -> None:
    path = str(Path(os.environ["XDG_RUNTIME_DIR"]) / "greetd.sock")
    Path(path).unlink(missing_ok=True)
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(path)
        server.listen()
        server.settimeout(10)
        env = {**os.environ, "GREETD_SOCK": path}
        with subprocess.Popen(["quickshell", "-p", sys.argv[1]], env=env) as greeter:
            try:
                conn, _ = server.accept()
                with conn:
                    conn.settimeout(5)
                    if "--passwordless" in sys.argv:
                        keys("-s", "600", "user", "-k", "Return")
                        assert receive(conn, "create_session")["username"] == "user"
                        launch_session(conn, 0)
                    else:
                        exercise(conn)
                assert greeter.wait(timeout=5) == 0
            finally:
                if greeter.poll() is None:
                    greeter.terminate()


if __name__ == "__main__":
    main()
