"""Loop back SSH into a separate home, losing the first successful staging reply."""

import json
import os
import subprocess
import sys
from pathlib import Path

args = sys.argv[1:]
assert args[-2] == "alex@devbox" and args[args.index("-p") + 1] == "2222"
assert "ATOWM_TOKEN" not in os.environ
guest = Path.home() / "guest"
os.chdir(guest)
os.environ["HOME"] = str(guest)
command = args[-1]
if command == "atowm-action-host":
    data = sys.stdin.buffer.read()
    op = json.loads(data)["op"]
    with (guest / "requests").open("ab") as log:
        log.write(data + b"\n")
    reply = subprocess.check_output([command], input=data)
    if op == "prepare" and json.loads(reply)["status"] == "ok":
        sys.exit(255)
    sys.stdout.buffer.write(reply)
elif "-R" in args:
    remote, local = args[args.index("-R") + 1].split(":")
    Path(remote).symlink_to(local)
    os.execlp("sh", "sh", "-c", command)
else:
    sys.exit(42)  # No zmx.
