"""Order passive workspace reads and keyboard actions on the GTK main context."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor

from atowm.session import sway
from atowm.ui.bindings import GLib


class Desktops:
    """One outstanding read, plus a trailing read for events received in flight."""

    def __init__(
        self,
        apply: Callable[[list[sway.Node]], None],
        action: Callable[[str], None],
        report: Callable[[str, str], object],
    ) -> None:
        self.apply, self.action, self.report = apply, action, report
        # Key bindings must not queue behind slow Git discovery.
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="workspaces")
        self.read: Future[list[sway.Node]] | None = None
        self.dirty = False
        self.waiting: list[str] = []
        self.retry = 0
        self.closed = False

    def refresh(self) -> None:
        if self.closed:
            return
        if self.read:
            self.dirty = True
            return
        self.cancel_retry()
        self.read = self.pool.submit(lambda: sway.query("get_workspaces"))
        self.read.add_done_callback(lambda result: GLib.idle_add(self.done, result))

    def binding(self, action: str) -> None:
        # A binding following a native focus event must see the new workspace.
        if self.read or self.retry:
            self.waiting.append(action)
            if self.retry:
                self.refresh()
        else:
            self.action(action)

    def done(self, result: Future[list[sway.Node]]) -> None:
        if result is not self.read:
            return
        self.read = None
        if self.dirty:
            self.dirty = False
            self.refresh()
            return
        try:
            desktops = result.result()
        except (OSError, ValueError) as error:
            # Never replay a destructive shortcut later against a different focus.
            self.waiting.clear()
            self.report("Could not refresh workspaces", str(error))
            self.retry = GLib.timeout_add_seconds(2, self.retry_read)
            return
        self.apply(desktops)
        waiting, self.waiting = self.waiting, []
        for action in waiting:
            self.action(action)

    def retry_read(self) -> None:
        self.retry = 0
        self.refresh()

    def cancel_retry(self) -> None:
        if self.retry:
            GLib.source_remove(self.retry)
            self.retry = 0

    def supersede(self) -> None:
        # A command with synchronous read-back supersedes any older snapshot.
        # Drop shortcuts queued for the previous focus rather than retargeting.
        self.cancel_retry()
        self.waiting.clear()
        if self.read:
            self.read.cancel()
            self.read = None
        self.dirty = False

    def stop(self) -> None:
        self.closed = True
        self.supersede()
        self.pool.shutdown(wait=False, cancel_futures=True)
