"""One wl-paste event. Only forward complete, bounded, non-sensitive offers."""

import os
import signal
import sys
import time

if __name__ == "__main__" and os.environ.get("CLIPBOARD_STATE") == "data":
    started = time.monotonic()
    limit = int(sys.argv[1])
    signal.alarm(5)
    data = sys.stdin.buffer.read(limit + 1)
    signal.alarm(0)
    if 0 < len(data) <= limit:
        # wl-paste waits for each invocation, so frames cannot interleave.
        sys.stdout.buffer.write(f"{started} {len(data)}\n".encode())
        sys.stdout.buffer.write(data)
