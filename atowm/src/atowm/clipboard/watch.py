"""Observe only the regular Wayland clipboard, independently of keyboard focus."""

import os
import signal
import subprocess
import sys
import threading
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

from atowm.clipboard.history import Clip, History, Policy
from atowm.environment import INHERITED
from atowm.ui.bindings import GdkPixbuf, GLib

RECEIVER = Path(__file__).with_name("receive.py")


def image(data: bytes) -> Clip | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        kind = "png"
    elif data.startswith(b"\xff\xd8\xff"):
        kind = "jpeg"
    else:
        return None
    loader = GdkPixbuf.PixbufLoader.new_with_type(kind)
    dimensions = ""

    # Use the signal argument. Capturing loader keeps the full decode alive
    # in a reference cycle long after the thumbnail has been returned.
    def resize(source: GdkPixbuf.PixbufLoader, width: int, height: int) -> None:
        nonlocal dimensions
        if width * height > 32_000_000:
            source.set_size(1, 1)
            return
        dimensions = f"{width} × {height}"
        ratio = min(1, 480 / width, 112 / height)
        source.set_size(max(1, round(width * ratio)), max(1, round(height * ratio)))

    loader.connect("size-prepared", resize)
    try:
        try:
            loader.write(data)
        finally:
            loader.close()
    except GLib.Error:
        return None
    if dimensions and (preview := loader.get_pixbuf()):
        return Clip(data, f"image/{kind}", "Image", f"Image · {dimensions}", thumbnail=preview)
    return None


class Clipboard(History):
    def __init__(self, policy: Policy, changed: Callable[[], None], runtime: Path) -> None:
        super().__init__(policy)
        self.runtime = runtime
        self.changed = changed
        self.watchers: list[subprocess.Popen[bytes]] = []
        self.stopped = threading.Event()
        self.pending = threading.Semaphore(2)
        self.timer = GLib.timeout_add_seconds(15, self.expire)
        self.watch("text", 256 * 1024)
        if policy.images:
            self.watch("image", 8 * 1024 * 1024)

    def watch(self, kind: str, limit: int) -> None:
        receiver = [sys.executable, "-I", "-S", str(RECEIVER), str(min(limit, self.policy.maxBytes))]
        proc = subprocess.Popen(
            ["wl-paste", "--type", kind, "--watch", *receiver],
            stdout=subprocess.PIPE,
            start_new_session=True,
        )
        self.watchers.append(proc)
        threading.Thread(target=self.read, args=(proc, kind), daemon=True).start()

    def read(self, proc: subprocess.Popen[bytes], kind: str) -> None:
        assert proc.stdout
        with proc.stdout as stream:
            while header := stream.readline():
                stamp, length = header.split()
                data = stream.read(int(length))
                if self.stopped.is_set() or len(data) != int(length):
                    return
                self.offer(data, kind, float(stamp))
                # Do not retain the previous transfer while waiting for a new offer.
                del data
        proc.wait()

    def offer(self, data: bytes, kind: str, stamp: float) -> None:
        if self.paused or stamp < self.since:
            return
        clip = Clip.text(data) if kind == "text" else image(data)
        if clip:
            clip.stamp = stamp
            # Backpressure during GTK stalls keeps queued images bounded.
            self.pending.acquire()
            GLib.idle_add(self.receive, clip)

    def receive(self, clip: Clip) -> None:
        self.pending.release()
        if not self.stopped.is_set() and self.add(clip):
            self.changed()

    def restore(self, clip: Clip) -> None:
        # wl-copy unlinks its private staging file and serves the selection until replaced.
        subprocess.run(
            ["wl-copy", "--type", clip.mime],
            input=clip.data,
            env={**INHERITED, "TMPDIR": str(self.runtime)},
            timeout=5,
            check=True,
        )

    def expire(self) -> bool:
        if self.prune():
            self.changed()
        return True

    def stop(self) -> None:
        self.stopped.set()
        GLib.source_remove(self.timer)
        self.pending.release(len(self.watchers))
        for proc in self.watchers:
            if proc.poll() is None:
                with suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGTERM)
                proc.wait()
        self.clear()
