"""Debounce text changes on GTK and run at most one preview at a time."""

from collections.abc import Callable
from concurrent.futures import Executor, Future

from atowm.ui.bindings import GLib


class Debounced[T]:
    def __init__(
        self,
        pool: Executor,
        delay: int,
        compute: Callable[[str], T],
        deliver: Callable[[Future[T]], None],
    ) -> None:
        self.pool, self.delay = pool, delay
        self.compute, self.deliver = compute, deliver
        self.timer = 0
        self.running: Future[T] | None = None
        self.draft: str | None = None
        self.latest: str | None = None

    def cancel(self) -> None:
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        self.latest = None

    def invalidate(self) -> None:
        """Discard in-flight results even if the same draft is scheduled again."""
        self.cancel()
        self.draft = None

    def schedule(self, text: str) -> None:
        self.cancel()
        self.latest = text
        self.timer = GLib.timeout_add(self.delay, self.start)

    def flush(self, text: str) -> None:
        """Request the latest value now, reusing any matching computation."""
        self.cancel()
        self.latest = text
        self.start()

    def start(self) -> None:
        self.timer = 0
        if self.running or self.latest is None:
            return
        self.draft = self.latest
        self.running = self.pool.submit(self.compute, self.draft)
        self.running.add_done_callback(lambda result: GLib.idle_add(self.ready, result))

    def ready(self, result: Future[T]) -> None:
        self.running = None
        if self.latest is not None and self.latest == self.draft:
            self.cancel()
            self.deliver(result)
        elif not self.timer and self.latest is not None:
            self.start()
