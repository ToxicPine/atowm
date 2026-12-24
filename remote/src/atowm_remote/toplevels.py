"""List and close the windows of a private display over its Wayland socket.

This speaks the few wlr-foreign-toplevel-management messages it needs. The compositor sends every
change, so nothing polls.
"""

from __future__ import annotations

import socket
import struct
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from atowm_common.protocol import OutcomeUnknown

TIMEOUT = 3
MANAGER = "zwlr_foreign_toplevel_manager_v1"

_DISPLAY = 1  # The object every connection starts with.
# Requests.
_SYNC = 0
_GET_REGISTRY = 1
_BIND = 0
_CLOSE = 5
# Events.
_ERROR = 0
_GLOBAL = 0
_TOPLEVEL = 0
_TITLE = 0
_STATE = 4
_DONE = 5
_CLOSED = 6
_ACTIVATED = 2

_WORD = struct.Struct("=I")
_HEADER = struct.Struct("=II")


@dataclass
class Window:
    title: str = ""
    focused: bool = False
    complete: bool = False  # The first batch of its properties has arrived.


def _string(text: str) -> bytes:
    data = text.encode() + b"\0"
    return _WORD.pack(len(data)) + data.ljust((len(data) + 3) & ~3, b"\0")


def _word(body: bytes, offset: int = 0) -> int:
    return _WORD.unpack_from(body, offset)[0]


def _block(body: bytes, offset: int = 0) -> bytes:
    """A length-prefixed string or array."""
    return body[offset + 4 : offset + 4 + _word(body, offset)]


class Toplevels:
    """The windows of one display. Read from it whenever its socket is readable."""

    def __init__(self, path: Path) -> None:
        self._windows: dict[int, Window] = {}
        self._data = b""
        self._last = _DISPLAY
        self._list: int | None = None
        self._manager: tuple[int, int] | None = None
        self._channel = socket.socket(socket.AF_UNIX)
        try:
            self._channel.settimeout(TIMEOUT)
            self._channel.connect(str(path))
            self._registry = self._new()
            self._send(_DISPLAY, _GET_REGISTRY, _WORD.pack(self._registry))
            self._roundtrip()
            if self._manager is None:
                raise ValueError("The display cannot list its windows")
            name, version = self._manager
            self._list = self._new()
            self._send(
                self._registry,
                _BIND,
                _WORD.pack(name) + _string(MANAGER) + _HEADER.pack(min(version, 3), self._list),
            )
            self._roundtrip()
        except BaseException:
            self._channel.close()
            raise

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self._channel.close()

    def fileno(self) -> int:
        return self._channel.fileno()

    @property
    def windows(self) -> list[Window]:
        return [window for window in self._windows.values() if window.complete]

    def read(self) -> bool:
        """Apply the changes that have arrived. False means the display has ended."""
        try:
            data = self._channel.recv(65536)
        except ConnectionResetError:
            return False
        if not data:
            return False
        self._data += data
        for target, event, body in self._messages():
            self._apply(target, event, body)
        return True

    def close(self, window: Window) -> None:
        """Ask one window to close, once. Success means the compositor has passed the request on."""
        handle = next(key for key, value in self._windows.items() if value is window)
        try:
            self._send(handle, _CLOSE)
            self._roundtrip()
        except (OSError, ValueError) as error:
            raise OutcomeUnknown("Lost the display's reply. Check its windows before retrying.") from error

    def _new(self) -> int:
        """The next object ID. The compositor refuses a gap in them."""
        self._last += 1
        return self._last

    def _send(self, target: int, request: int, body: bytes = b"") -> None:
        self._channel.sendall(_HEADER.pack(target, (8 + len(body)) << 16 | request) + body)

    def _roundtrip(self) -> None:
        """Wait until the compositor has handled every earlier request."""
        callback = self._new()
        self._send(_DISPLAY, _SYNC, _WORD.pack(callback))
        deadline = time.monotonic() + TIMEOUT
        finished = False
        while not finished:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("The display did not answer")
            self._channel.settimeout(remaining)
            data = self._channel.recv(65536)
            if not data:
                raise ConnectionResetError("The display has ended")
            self._data += data
            for target, event, body in self._messages():
                if target == callback:
                    finished = True
                else:
                    self._apply(target, event, body)
        self._channel.settimeout(TIMEOUT)

    def _messages(self) -> Iterator[tuple[int, int, bytes]]:
        while len(self._data) >= _HEADER.size:
            target, word = _HEADER.unpack_from(self._data)
            size = word >> 16
            if size < _HEADER.size:
                raise ValueError("Invalid message from the display")
            if len(self._data) < size:
                return
            body = self._data[_HEADER.size : size]
            self._data = self._data[size:]
            yield target, word & 0xFFFF, body

    def _apply(self, target: int, event: int, body: bytes) -> None:
        if target == _DISPLAY and event == _ERROR:
            raise ValueError(_block(body, 8).rstrip(b"\0").decode(errors="replace"))
        if target == self._registry and event == _GLOBAL:
            interface = _block(body, 4)
            if interface.rstrip(b"\0") == MANAGER.encode():
                self._manager = _word(body), _word(body, len(body) - 4)
        elif target == self._list and event == _TOPLEVEL:
            self._windows[_word(body)] = Window()
        elif window := self._windows.get(target):
            if event == _TITLE:
                window.title = _block(body).rstrip(b"\0").decode(errors="replace")
            elif event == _STATE:
                states = _block(body)
                window.focused = _ACTIVATED in struct.unpack(f"={len(states) // 4}I", states)
            elif event == _DONE:
                window.complete = True
            elif event == _CLOSED:
                del self._windows[target]
