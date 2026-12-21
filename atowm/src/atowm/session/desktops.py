"""Order passive workspace reads and keyboard actions on the GTK main context."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor

from atowm.session import sway
from atowm.ui.bindings import GLib

GUIDES = ("workspaces", "panes", "tabs")
BROWSE = {"workspace-previous", "workspace-next", "guide-previous", "guide-next", "0"}
UNCOMMITTED = {*GUIDES, *BROWSE, "super-hold"}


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

    def binding(self, action: str, *, guide_open: bool = False) -> None:
        if action in ("microphone", "camera"):
            # Cancel only unfinished navigation. A previous Super release
            # or explicit selection ends a gesture and must stay ordered.
            while self.waiting and self.waiting[-1] in UNCOMMITTED:
                self.waiting.pop()
            return self.action(action)
        if not self.waiting:
            # Dialogs such as System Controls still need the focused monitor.
            if action in ("sidebar", "hide-notifications"):
                return self.action(action)
            # A visible guide owns its displayed targets. Resolve its input
            # before the guide can close and turn a pane digit into a workspace.
            if guide_open and (
                action in BROWSE or action.isdigit() or action in ("guide-accept", "super-release")
            ):
                return self.action(action)
            if action == "super-release":
                return

        # A binding following a native focus event must see the new workspace.
        if self.focus is None:
            # The rail can retain its previous task while outputs settle.
            # It is not a safe target, even if a later read finds focus.
            if not self.read:
                self.refresh()
            return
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
        previous, self.focus = self.focus, ident if focused else None
        waiting, self.waiting = self.waiting, []
        if self.focus is None or previous != self.focus:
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
