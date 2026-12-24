"""A display that answers window requests like the compositor and records what was closed."""

import socket
import struct
from pathlib import Path
from threading import Thread
from typing import Self

FIRST = 0xFF000000
MANAGER = b"zwlr_foreign_toplevel_manager_v1"


def event(target: int, code: int, *parts: int | bytes) -> bytes:
    """Parts are words, or strings and arrays that get a length prefix."""
    body = b"".join(
        struct.pack("=I", part)
        if isinstance(part, int)
        else struct.pack("=I", len(part)) + part.ljust((len(part) + 3) & ~3, b"\0")
        for part in parts
    )
    return struct.pack("=II", target, (8 + len(body)) << 16 | code) + body


def display_error(text: str) -> bytes:
    return event(1, 0, 1, 0, text.encode() + b"\0")


class Display:
    """The last title belongs to the focused window."""

    def __init__(self, directory: Path, *titles: str) -> None:
        self.titles = list(titles)
        self.closed: list[str] = []
        self.after_close: bytes | None = None  # Sent before hanging up, in place of an answer.
        self.path = directory / "wayland-0"

    def __enter__(self) -> Self:
        self.path.unlink(missing_ok=True)
        self.listener = socket.socket(socket.AF_UNIX)
        self.listener.bind(str(self.path))
        self.listener.listen()
        self.thread = Thread(target=self.serve)
        self.thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self.listener.shutdown(socket.SHUT_RDWR)
        self.listener.close()
        self.thread.join()

    def serve(self) -> None:
        while True:
            try:
                channel, _ = self.listener.accept()
            except OSError:
                return
            self.newest = 1
            with channel, channel.makefile("rb") as requests:
                while header := requests.read(8):
                    target, word = struct.unpack("=II", header)
                    body = requests.read((word >> 16) - 8)
                    if target >= FIRST:
                        assert word & 0xFFFF == 5, "Expected only close requests"
                        self.closed.append(self.titles[target - FIRST])
                        if self.after_close is not None:
                            channel.sendall(self.after_close)
                            break
                    elif reply := self.answer(target, word & 0xFFFF, body):
                        channel.sendall(reply)

    def created(self, body: bytes) -> int:
        """The new object at the end of a request. Like libwayland, refuse a gap in the IDs."""
        (number,) = struct.unpack("=I", body[-4:])
        assert number == self.newest + 1, "Object IDs must be consecutive"
        self.newest = number
        return number

    def answer(self, target: int, request: int, body: bytes) -> bytes:
        if (target, request) == (1, 0):  # wl_display.sync
            return event(self.created(body), 0, 0)
        if (target, request) == (1, 1):  # wl_display.get_registry
            self.registry = self.created(body)
            return b"".join(
                event(self.registry, 0, number, name + b"\0", version)
                for number, name, version in ((7, b"wl_shm", 1), (9, MANAGER, 3))
            )
        assert (target, request) == (self.registry, 0), "Expected a registry binding"
        number, version = struct.unpack("=I", body[:4])[0], struct.unpack("=I", body[-8:-4])[0]
        manager = self.created(body)
        assert (number, version) == (9, 3)
        reply = b""
        for index, title in enumerate(self.titles):
            handle = FIRST + index
            focused = index == len(self.titles) - 1
            reply += (
                event(manager, 0, handle)
                + event(handle, 0, title.encode() + b"\0")
                + event(handle, 1, b"editor\0")
                + event(handle, 4, struct.pack("=2I", 0, 2) if focused else b"")
                + event(handle, 5)
            )
        return reply
