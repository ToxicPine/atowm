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
        apply: Callable[[list[sway.Node], bool], bool],
        action: Callable[[str], None],
        report: Callable[[str, str], object],
    ) -> None:
        self.apply, self.action, self.report = apply, action, report
        # Key bindings must not queue behind slow Git discovery.
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="workspaces")
        self.read: Future[list[sway.Node]] | None = None
        self.dirty = self.trailing = False
        self.waiting: list[str] = []
        self.focus: int | None = None
        self.retry = 0
        self.failures = 0
        self.closed = False

    def focused(self, ident: int) -> None:
        # A second native focus change can arrive before the first read
        # completes. Never redirect an intervening shortcut to the new target.
        if self.focus != ident:
            self.waiting.clear()
        self.focus = ident
        self.refresh()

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
        dirty, self.dirty = self.dirty, False
        # Skip an obsolete result once. Under continuous changes, publish
        # the trailing sample and keep reading so the rail still advances.
        if dirty and not self.trailing:
            self.trailing = True
            self.refresh()
            return
        self.trailing = False
        try:
            desktops = result.result()
        except (OSError, ValueError) as error:
            # Never replay a destructive shortcut later against a different focus.
            self.waiting.clear()
            if not self.failures:
                self.report("Could not refresh workspaces", str(error))
            self.failures = min(5, self.failures + 1)
            self.retry = GLib.timeout_add_seconds(2**self.failures, self.retry_read)
            return
        self.accept(desktops, force=False, pending=dirty)
        # Applying an unfamiliar desktop can rename it. Start the next
        # read only after that rename, so we cannot adopt it twice.
        if dirty:
            self.refresh()

    def sync(self, force: bool) -> None:
        # Command read-back is authoritative even if a passive read was
        # already running. Preserve shortcuts for the same workspace.
        self.cancel_read()
        try:
            desktops = sway.query("get_workspaces")
        except (OSError, ValueError):
            self.waiting.clear()
            self.refresh()
            raise
        self.accept(desktops, force=force)

    def accept(self, desktops: list[sway.Node], *, force: bool, pending: bool = False) -> None:
        self.failures = 0
        ident = next((d.get("id") for d in desktops if d.get("focused")), None)
        if pending and self.focus is not None and ident != self.focus:
            return
        focused = self.apply(desktops, force)
        previous, self.focus = self.focus, ident
        waiting, self.waiting = self.waiting, []
        if not focused or (previous is not None and previous != ident):
            return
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
        self.cancel_read()
        self.focus = None
        self.waiting.clear()

    def cancel_read(self) -> None:
        self.cancel_retry()
        if self.read:
            self.read.cancel()
            self.read = None
        self.dirty = self.trailing = False

    def stop(self) -> None:
        self.closed = True
        self.supersede()
        self.pool.shutdown(wait=False, cancel_futures=True)
