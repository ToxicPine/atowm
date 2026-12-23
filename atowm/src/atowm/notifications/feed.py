"""Session-only notification history and the scrollable, timed preview queue."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from atowm.reading import Observable


@dataclass(frozen=True)
class Policy:
    visible: int = 2
    limit: int = 100
    timeout: int = 7

    def __post_init__(self) -> None:
        if not 1 <= self.visible <= self.limit or self.timeout < 1:
            raise ValueError("Invalid notification count or timeout")


@dataclass
class Notice:
    source: str
    title: str
    body: str
    task: str = ""
    actions: tuple[tuple[str, str], ...] = ()
    urgent: bool = False
    internal: bool = False
    resident: bool = False
    transient: bool = False
    timeout_ms: int = -1
    default_action: tuple[str, Callable[[], None]] | None = None
    stamp: float = field(default_factory=time.time)
    id: int = 0
    read: bool = False
    duration: float = 0
    remaining: float = 0


class Feed:
    def __init__(self, policy: Policy, closed: Callable[[int, int], None]) -> None:
        self.policy = policy
        self.closed = closed
        self.quiet = Observable(False)
        self.unread = Observable(0)
        self.listeners: set[Callable[[Notice], None]] = set()
        self.history: dict[int, Notice] = {}
        self.queue: list[int] = []
        self.offset = 0
        self.capacity = policy.visible
        self.serial = 0
        self.paused = False
        self.feedback = 0

    def subscribe(self, receive: Callable[[Notice], None]) -> Callable[[], None]:
        """Deliver new notices and replacements, without replaying the inbox."""
        self.listeners.add(receive)
        return lambda: self.listeners.discard(receive)

    def _recount(self) -> None:
        self.unread.publish(sum(not item.read and not item.transient for item in self.history.values()))

    def mark_read(self, item: Notice) -> None:
        if self.history.get(item.id) is item and not item.read:
            item.read = True
            self.hide(item.id)
            self._recount()

    @property
    def visible(self) -> list[int]:
        if self.paused:
            # A dialog can report its own error without scrolling or timing
            # the stack behind it.
            return [self.feedback] if self.feedback in self.queue else []
        return self.queue[self.offset : self.offset + self.capacity]

    @property
    def below(self) -> int:
        if self.paused:
            return 0
        return max(0, len(self.queue) - self.capacity - self.offset)

    def scroll(self, step: int) -> None:
        end = max(0, len(self.queue) - self.capacity)
        self.offset = max(0, min(self.offset + step, end))

    def push(self, item: Notice, replace: int = 0, preview: bool = True) -> int:
        old = self.history.get(replace)
        if old is not None and old.task == item.task and old.internal == item.internal:
            item.id = replace
            del self.history[replace]
        else:
            self.serial += 1
            item.id = self.serial
        item.remaining = item.duration = (
            self.policy.timeout if item.timeout_ms <= 0 else item.timeout_ms / 1000
        )
        self.history[item.id] = item
        for receive in tuple(self.listeners):
            receive(item)
        if not preview:
            self.hide(item.id)
        elif item.id not in self.queue:
            self.queue.append(item.id)
        if len(self.history) > self.policy.limit:
            self.remove(next(iter(self.history)), 1)
        else:
            self._recount()
        return item.id

    def hide(self, ident: int) -> None:
        if ident in self.queue:
            pos = self.queue.index(ident)
            self.queue.pop(pos)
            if pos < self.offset:
                self.offset -= 1
            self.scroll(0)

    def remove(self, ident: int, reason: int = 2) -> None:
        self.hide(ident)
        item = self.history.pop(ident, None)
        if item is None:
            return
        self._recount()
        if not item.task and not item.internal:
            self.closed(ident, reason)

    def tick(self, elapsed: float, displayed: Iterable[Notice] | None = None) -> bool:
        """Charge only the messages on screen during this interval, even across a replacement."""
        changed = False
        if displayed is None:
            displayed = (self.history[i] for i in self.visible)
        for item in displayed:
            ident = item.id
            if self.history.get(ident) is not item or ident not in self.queue:
                changed = True  # The displayed card is stale and must be reconciled.
                continue
            if item.duration:
                item.remaining = max(0, item.remaining - elapsed)
                if not item.remaining:
                    if item.transient:
                        self.remove(ident, 1)
                    else:
                        self.hide(ident)
                    changed = True
        return changed
