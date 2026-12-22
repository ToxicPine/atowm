"""Serve a bounded subscription without doing serialization in state listeners."""

from __future__ import annotations

import json
import logging
import socket
import time
from collections.abc import Callable
from functools import partial
from pathlib import Path

from atowm_common.events import MAX_PACKET, STATE_TOPICS

from atowm.ui.bindings import GLib

type Detach = Callable[[], None]
type Encode = Callable[[], object]
type Notify = Callable[[Encode], None]
type Topic = Callable[[Notify], Detach]
type Update = tuple[float, str, Encode]


class DesktopEvents:
    @classmethod
    def start(cls, path: Path, topics: dict[str, Topic]) -> DesktopEvents | None:
        try:
            return cls(path, topics)
        except OSError as error:
            logging.warning("Desktop events unavailable: %s", error)
            return None

    def __init__(self, path: Path, topics: dict[str, Topic]) -> None:
        self.path, self.topics = path, topics
        self.client: socket.socket | None = None
        self.watch = self.idle = 0
        self.detach: list[Detach] = []
        self.snapshot: dict[str, Update] = {}
        self.pending: dict[str, Update] = {}
        self.messages: list[Update] = []
        self.last: dict[str, object] = {}
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        try:
            self.listener.setblocking(False)
            # The session lock excludes another publisher. Clear a stale socket only.
            if path.is_socket():
                path.unlink()
            self.listener.bind(str(path))
            path.chmod(0o600)
            self.listener.listen(1)
            self.watch_listener()
        except OSError:
            self.listener.close()
            raise

    def watch_listener(self) -> bool:
        self.accept_watch = GLib.io_add_watch(
            GLib.IOChannel.unix_new(self.listener.fileno()),
            GLib.PRIORITY_DEFAULT,
            GLib.IOCondition.IN,
            self.accept,
        )
        return False

    def accept(self, *_: object) -> bool:
        try:
            client, _ = self.listener.accept()
        except BlockingIOError:
            return True
        except OSError as error:
            # With no file descriptors left the listener stays readable. Give
            # GTK a chance to recover instead of spinning on the same client.
            logging.warning("Could not accept desktop event reader: %s", error)
            self.accept_watch = GLib.timeout_add_seconds(1, self.watch_listener)
            return False
        if self.client:
            client.close()
            return True
        self.client = client
        try:
            client.setblocking(False)
            self.watch = GLib.io_add_watch(
                GLib.IOChannel.unix_new(client.fileno()),
                GLib.PRIORITY_DEFAULT,
                GLib.IOCondition.HUP | GLib.IOCondition.ERR | GLib.IOCondition.IN,
                self.disconnected,
            )
            for name, subscribe in self.topics.items():
                self.detach.append(subscribe(partial(self.queue, name)))
            # State subscriptions replay immediately. Keep later changes and
            # individual messages separate even before the first idle turn.
            self.snapshot, self.pending = self.pending, {}
        except Exception:
            logging.exception("Could not start desktop event subscription")
            self.disconnect()
        return True

    def queue(self, name: str, encode: Encode) -> None:
        update = (time.monotonic(), name, encode)
        if name in STATE_TOPICS:
            self.pending[name] = update
        elif len(self.messages) < 128:
            self.messages.append(update)
        else:
            # Apply the same bounded backpressure as a full socket.
            self.disconnect()
            return
        if not self.idle:
            self.idle = GLib.idle_add(self.flush)

    def send(self, **packet: object) -> None:
        data = json.dumps(packet, ensure_ascii=False, separators=(",", ":")).encode()
        if len(data) > MAX_PACKET or not self.client or self.client.send(data) != len(data):
            raise OSError("Cannot deliver desktop event")

    def flush(self) -> bool:
        self.idle = 0
        snapshot, self.snapshot = self.snapshot, {}
        updates, self.messages = self.messages, []
        updates.extend(self.pending.values())
        self.pending.clear()
        try:
            if snapshot:
                self.last = {name: encode() for _, name, encode in snapshot.values()}
                self.send(time=max(t for t, _, _ in snapshot.values()), event="shell", state=self.last)
            for when, name, encode in sorted(updates, key=lambda item: item[0]):
                value = encode()
                if name in STATE_TOPICS:
                    if value == self.last.get(name):
                        continue
                    self.last[name] = value
                self.send(time=when, event=name, value=value)
        except OSError:
            self.disconnect()
        except Exception:
            logging.exception("Could not encode desktop events")
            self.disconnect()
        return False

    def disconnected(self, *_: object) -> bool:
        self.watch = 0
        self.disconnect()
        return False

    def disconnect(self) -> None:
        for source in (self.watch, self.idle):
            if source:
                GLib.source_remove(source)
        self.watch = self.idle = 0
        if self.client:
            self.client.close()
            self.client = None
        for detach in self.detach:
            detach()
        self.detach.clear()
        self.snapshot.clear()
        self.pending.clear()
        self.messages.clear()
        self.last.clear()

    def close(self) -> None:
        self.disconnect()
        GLib.source_remove(self.accept_watch)
        self.listener.close()
        self.path.unlink(missing_ok=True)
