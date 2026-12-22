"""Session-owned readings and serialized device operations. Only GTK publishes."""

from __future__ import annotations

import logging
import subprocess
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass

from atowm.reading import Absent, Checking, Failed, Reading, Ready, State, Unavailable
from atowm.ui.bindings import Gio, GLib

type Report = Callable[[str, str], object]


@dataclass(frozen=True)
class Level:
    percent: int
    muted: bool = False
    maximum: int = 100


def error_detail(error: Exception) -> str:
    if isinstance(error, (subprocess.TimeoutExpired, TimeoutError)):
        return "The device took too long to respond."
    if isinstance(error, GLib.Error):
        if error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.TIMED_OUT):
            return "Service timed out"
        remote = Gio.DBusError.get_remote_error(error) or ""
        if remote.endswith((".AccessDenied", ".NotAuthorized")):
            return "Permission denied"
        if remote.endswith((".NoReply", ".Timeout")):
            return "Service timed out"
        if not remote or remote.endswith((".ServiceUnknown", ".NameHasNoOwner")):
            return "Service unavailable"
        return "The service rejected the request."
    if isinstance(error, PermissionError):
        return "Permission needed"
    if isinstance(error, subprocess.CalledProcessError):
        return (error.stderr or "").strip() or "Device request failed"
    if isinstance(error, OSError) and error.strerror:
        return error.strerror
    if isinstance(error, (KeyError, TypeError, IndexError)):
        return "Incomplete device information"
    return str(error) or "Device request failed"


class Device[T](State[T]):
    """One in-flight operation. Collapse invalidations and keep the last write per key."""

    def __init__(
        self,
        pool: ThreadPoolExecutor,
        report: Report,
        name: str,
        read: Callable[[], T | None],
        *,
        absent: str = "Unavailable",
        confirmation_timeout: float = 0,
    ) -> None:
        super().__init__()
        self.pool, self.report, self.name, self.read = pool, report, name, read
        self.absent = absent
        self.confirmation_timeout = confirmation_timeout
        self.deadline = 0.0
        self.retry = 0
        self.confirmed: Reading[T] = Checking()
        self.running = self.dirty = self.stopped = False
        self.pending: dict[str, Callable[[], T | None]] = {}
        self.after_write: Callable[[bool], None] | None = None

    @property
    def writing(self) -> bool:
        return not isinstance(self.current, Unavailable) and self.current.pending

    def refresh(self) -> None:
        if self.stopped:
            return
        if self.running:
            self.dirty = True
        else:
            self._start(self.read, None)

    def refresh_from[U](self, source: Future[U], lookup: Callable[[U], T | None]) -> None:
        """Reserve a passive read while a shared enumeration finishes off-thread."""
        if self.stopped or self.running:
            self.refresh()
            return
        self.running = True

        def ready() -> None:
            if not self.stopped:
                self._start(lambda: lookup(source.result()), None)

        source.add_done_callback(lambda _: GLib.idle_add(ready))

    def submit(self, write: Callable[[], T | None], optimistic: T, *, key: str = "value") -> None:
        if self.stopped:
            return
        # A newer intent supersedes a scheduled read-back immediately.
        self._cancel_retry()
        self.publish(Ready(optimistic, pending=True))
        if self.running:
            self.pending[key] = write
        else:
            self._write(write, key)

    def _write(self, operation: Callable[[], T | None], key: str) -> None:
        self.deadline = time.monotonic() + self.confirmation_timeout
        self._start(operation, key)

    def _start(self, operation: Callable[[], T | None], key: str | None) -> None:
        self.running = True
        future = self.pool.submit(operation)
        future.add_done_callback(lambda result: GLib.idle_add(self.done, result, key))

    def _cancel_retry(self) -> None:
        if self.retry:
            GLib.source_remove(self.retry)
            self.retry = 0
            self.running = False

    def _verify(self, key: str) -> None:
        self.retry = 0
        self._start(self.read, key)

    def stop(self, *, disconnected: bool = False) -> None:
        self.stopped = True
        self._cancel_retry()
        self.listeners.clear()
        if disconnected and (self.writing or self.after_write):
            self.report(f"Could not change {self.name}", "Device disconnected")
        self.pending.clear()
        self.after_write = None

    def confirmed_write(self, value: T) -> bool:
        return True

    def done(self, result: Future[T | None], key: str | None) -> None:
        if self.stopped:
            return
        try:
            value = result.result()
            if key is not None:
                if value is None:
                    raise ValueError("Device disconnected")
                self.confirmed = Ready(value)
                if not self.pending and not self.confirmed_write(value):
                    if time.monotonic() >= self.deadline:
                        raise ValueError("The device did not confirm the change.")
                    # Keep the optimistic reading without sleeping a worker.
                    self.retry = GLib.timeout_add(250, self._verify, key)
                    return
            else:
                self.confirmed = Ready(value) if value is not None else Absent(self.absent)
        except Exception as error:
            if not isinstance(
                error, (GLib.Error, OSError, subprocess.SubprocessError, ValueError, KeyError)
            ):
                logging.exception("Unexpected failure reading %s", self.name)
            if key is None:
                self.confirmed = Failed(error_detail(error))
            elif key not in self.pending:
                self.report(f"Could not change {self.name}", error_detail(error))
                self.dirty = True
                if self.after_write:
                    callback, self.after_write = self.after_write, None
                    callback(False)
        if self.pending:
            next_key = next(iter(self.pending))
            self._write(self.pending.pop(next_key), next_key)
            return
        self.running = False
        # A fresh invalidation requests another sample. Still publish this
        # one so a continuous stream can't starve observers.
        self.publish(self.confirmed)
        if self.after_write:
            callback, self.after_write = self.after_write, None
            callback(not isinstance(self.confirmed, Unavailable))
        if self.dirty:
            self.dirty = False
            self.refresh()
