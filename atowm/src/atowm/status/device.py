"""Run device operations off the GTK thread and reconcile optimistic changes."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from concurrent.futures import Future
from typing import TYPE_CHECKING

from atowm.ui.bindings import GLib

if TYPE_CHECKING:
    from atowm.status.controls import Controls


def error_detail(error: Exception) -> str:
    if isinstance(error, (subprocess.TimeoutExpired, TimeoutError)):
        return "The device took too long to respond."
    if isinstance(error, GLib.Error):
        return "The system service could not apply the change."
    if isinstance(error, subprocess.CalledProcessError):
        detail = (error.stderr or "").strip()
        return detail if detail else "The device rejected the change."
    if isinstance(error, OSError) and error.strerror:
        return error.strerror
    return str(error)


class DeviceQueue[T]:
    """Keep the final value of a drag without dropping a separate mute request."""

    def __init__(
        self, panel: Controls, name: str, read: Callable[[], T], display: Callable[[T | None], None]
    ) -> None:
        self.panel, self.name, self.read, self.display = panel, name, read, display
        self.running = False
        self.writing = False
        self.confirmed: T | None = None
        self.read_error: Exception | None = None
        self.pending: dict[str, Callable[[], T]] = {}
        self.after_write: Callable[[bool], None] | None = None

    def refresh(self) -> None:
        if not self.running:
            self.submit()

    def submit(self, write: Callable[[], T] | None = None, *, key: str = "value") -> None:
        if write:
            self.writing = True
        if self.running:
            if write:
                self.pending[key] = write
            return
        self.running = True
        future = self.panel.ui.pool.submit(write or self.read)
        future.add_done_callback(lambda result: GLib.idle_add(self.done, result, key if write else None))

    def disconnect(self) -> None:
        if self.pending or self.after_write:
            self.panel.notify_error(f"Could not change {self.name}", "Device disconnected")
        self.pending.clear()
        self.after_write = None

    def done(self, result: Future[T], key: str | None) -> None:
        self.running = False
        self.writing = bool(self.pending)
        visible = self.panel.ui.prompt is self.panel and not self.panel.closing
        try:
            self.confirmed = result.result()
            self.read_error = None
        except (GLib.Error, OSError, subprocess.SubprocessError, ValueError, KeyError) as error:
            if key is None:
                self.read_error = error
                self.confirmed = None
            elif key not in self.pending:
                # The user may already have closed the panel. Only widget updates
                # depend on visibility. A rejected write always needs feedback.
                self.panel.notify_error(f"Could not change {self.name}", error_detail(error))
                if self.after_write:
                    callback, self.after_write = self.after_write, None
                    callback(False)
                if visible and not self.pending:
                    self.display(self.confirmed)
                    self.refresh()
                    return
        if self.pending:
            next_key = next(iter(self.pending))
            self.submit(self.pending.pop(next_key), key=next_key)
            return
        if visible:
            self.display(self.confirmed)
        if self.after_write:
            callback, self.after_write = self.after_write, None
            callback(self.confirmed is not None)
