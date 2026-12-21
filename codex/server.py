"""Start the per-user service on demand, then attach this SSH channel."""

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path


def connect(path: Path) -> None:
    # Type=exec confirms execve, not listen(). Never treat a leftover inode
    # as readiness or unlink a socket another login may already be using.
    deadline = time.monotonic() + 15
    while True:
        try:
            with socket.socket(socket.AF_UNIX) as probe:
                probe.settimeout(1)
                probe.connect(str(path))
            return
        except (FileNotFoundError, ConnectionRefusedError):
            if time.monotonic() >= deadline:
                raise TimeoutError("Codex service did not become ready") from None
            time.sleep(0.05)


def main() -> None:
    directory = json.loads(sys.stdin.buffer.readline(32768)) or str(Path.home())
    if not directory.startswith("/") or not directory.isprintable():
        sys.exit("Expected an absolute workspace directory")
    os.chdir(directory)
    path = Path(os.environ["XDG_RUNTIME_DIR"]) / "atowm-codex/server.sock"
    subprocess.run(["systemctl", "--user", "start", "atowm-codex.service"], check=True, timeout=10)
    connect(path)
    print(json.dumps(os.getcwd()), flush=True)
    os.execlp("codex", "codex", "app-server", "proxy", "--sock", str(path))


if __name__ == "__main__":
    main()
