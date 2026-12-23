"""Offer a remote application's menu bar to the desktop.

The desktop looks for the menus of a window under the process that owns it. For
a remote window that is this viewer, which passes the requests on over SSH.
"""

from __future__ import annotations

import os
import select
import socket
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from atowm_viewer.client import Tunnel


class Menus:
    def __init__(self, listener: socket.socket | None) -> None:
        self.listener = listener
        self.live = threading.Event()
        self.connect: Callable[[], Tunnel | None] = lambda: None

    def offer(self, connect: Callable[[], Tunnel | None] | None) -> None:
        """Serve over the current connection, or hold requests until there is one."""
        if connect:
            self.connect = connect
            self.live.set()
        else:
            self.live.clear()

    def serve(self) -> None:
        assert self.listener
        while True:
            try:
                desktop, _ = self.listener.accept()
            except OSError:
                return
            with desktop:
                self.live.wait()
                try:
                    tunnel = self.connect()
                except (ValueError, OSError):
                    tunnel = None
                if tunnel is None:
                    self.live.clear()  # Ask again after the next connection.
                    continue
                try:
                    relay(desktop, tunnel.stream)
                except OSError:
                    pass
                finally:
                    tunnel.stop()


def relay(desktop: socket.socket, remote: socket.socket) -> None:
    peers = {desktop: remote, remote: desktop}
    while True:
        for ready in select.select(list(peers), [], [])[0]:
            data = ready.recv(65536)
            if not data:
                return
            peers[ready].sendall(data)


@contextmanager
def menus() -> Iterator[Menus]:
    path = Path(os.environ.get("XDG_RUNTIME_DIR", "")) / f"menu-{os.getpid()}.sock"
    listener = socket.socket(socket.AF_UNIX)
    try:
        path.unlink(missing_ok=True)
        listener.bind(str(path))
        listener.listen()
    except OSError:
        # The window works without its menus.
        listener.close()
        yield Menus(None)
        return
    offered = Menus(listener)
    threading.Thread(target=offered.serve, daemon=True).start()
    try:
        yield offered
    finally:
        path.unlink(missing_ok=True)
