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
        self._waiting: list[str] = []
        self.focus: int | None = None
        self.retry = 0
        self.failures = 0
        self.closed = False

    def focused(self, ident: int) -> None:
        # A second native focus change can arrive before the first read
        # completes. Never redirect an intervening shortcut to the new target.
        if self.focus != ident:
            self._waiting.clear()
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

    @property
    def has_waiting_actions(self) -> bool:
        return bool(self._waiting)

    def cancel_trailing(self, actions: set[str]) -> None:
        while self._waiting and self._waiting[-1] in actions:
            self._waiting.pop()

    def dispatch(self, *actions: str) -> None:
        def run() -> None:
            # Later keys can depend on a failed action. A digit following
            # a failed pane guide must never select a workspace instead.
            for action in actions:
                self.action(action)

        self.attempt(run)

    def attempt(self, run: Callable[[], None]) -> None:
        try:
            run()
        except (OSError, ValueError) as error:
            self.report("Could not run shortcut", str(error))

    def when_focused(self, action: str) -> None:
        # A binding following a native focus event must see the new workspace.
        if self.focus is None:
            # The rail can retain its previous task while outputs settle.
            # It is not a safe target, even if a later read finds focus.
            if not self.read:
                self.refresh()
            return
        if self.read or self.retry:
            self._waiting.append(action)
            if self.retry:
                self.refresh()
        else:
            self.dispatch(action)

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
            self._waiting.clear()
            if not self.failures:
                self.report("Could not refresh workspaces", str(error))
            self.failures = min(5, self.failures + 1)
            self.retry = GLib.timeout_add_seconds(2**self.failures, self.retry_read)
            return
        try:
            self.accept(desktops, force=False, pending=dirty)
        finally:
            # Apply any desktop rename before the next read. A failed
            # keyboard action must not lose that outstanding refresh.
            if dirty:
                self.refresh()

    def sync(self, force: bool) -> None:
        # Command read-back is authoritative even if a passive read was
        # already running. Preserve shortcuts for the same workspace.
        self.cancel_read()
        try:
            desktops = sway.query("get_workspaces")
        except (OSError, ValueError):
            self._waiting.clear()
            self.refresh()
            raise
        self.accept(desktops, force=force)

    def accept(self, desktops: list[sway.Node], *, force: bool, pending: bool = False) -> None:
        self.failures = 0
        ident = next((d.get("id") for d in desktops if d.get("focused")), None)
        if pending and self.focus is not None and ident != self.focus:
            return
        focused = self.apply(desktops, force)
        previous, self.focus = self.focus, ident if focused else None
        waiting, self._waiting = self._waiting, []
        if self.focus is None or previous != self.focus:
            return
        self.dispatch(*waiting)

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
        self._waiting.clear()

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
