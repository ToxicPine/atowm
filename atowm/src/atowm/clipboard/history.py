"""Session-only clipboard. Keep the original bytes separate from the short preview."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from atowm.ui.bindings import GdkPixbuf


@dataclass(frozen=True)
class Policy:
    enable: bool = False
    limit: int = 50
    maxBytes: int = 32 * 1024 * 1024
    minutes: int = 60
    images: bool = True

    def __post_init__(self) -> None:
        if min(self.limit, self.maxBytes, self.minutes) < 1:
            raise ValueError("Clipboard limits must be positive")


@dataclass(eq=False)
class Clip:
    data: bytes
    mime: str
    kind: str
    title: str
    body: str = ""
    thumbnail: GdkPixbuf.Pixbuf | None = None
    pinned: bool = False
    stamp: float = field(default_factory=time.monotonic)

    @classmethod
    def text(cls, data: bytes) -> Clip | None:
        try:
            value = data.decode("utf-8")
        except UnicodeDecodeError:
            return None
        if not value.strip() or "\0" in value:
            return None
        first, _, rest = value.partition("\n")
        if value.startswith(("https://", "http://")) and len(value.split()) == 1:
            kind = "Link"
        elif rest and any(line.startswith((" ", "\t")) for line in rest.splitlines()):
            kind = "Code"
        else:
            kind = "Text"
        return cls(data, "text/plain;charset=utf-8", kind, first.rstrip("\r") or "…", rest)

    def matches(self, words: list[str]) -> bool:
        if not words:
            return True
        text = f"{self.kind} {self.title} {self.body} {self.mime}".casefold()
        if self.pinned:
            text += " pinned"
        return all(word in text for word in words)


class History:
    def __init__(self, policy: Policy) -> None:
        self.policy = policy
        self.items: list[Clip] = []
        self.paused = False
        self.since = 0.0

    def pause(self) -> None:
        self.paused = not self.paused
        self.since = time.monotonic()

    def clear(self) -> None:
        self.items.clear()
        # A transfer already in progress must not repopulate a cleared history.
        self.since = time.monotonic()

    def prune(self) -> bool:
        cutoff = time.monotonic() - self.policy.minutes * 60
        count = len(self.items)
        self.items[:] = [item for item in self.items if item.pinned or item.stamp > cutoff]
        return count != len(self.items)

    def add(self, clip: Clip) -> bool:
        if self.paused or clip.stamp < self.since or len(clip.data) > self.policy.maxBytes:
            return False
        self.prune()
        items = self.items.copy()
        for old in items:
            if old.data == clip.data:
                clip.pinned = old.pinned
                items.remove(old)
                break
        size = sum(len(item.data) for item in items) + len(clip.data)
        # Plan eviction before committing. If pins leave no room, keep the old list intact.
        for item in reversed(items.copy()):
            if len(items) < self.policy.limit and size <= self.policy.maxBytes:
                break
            if not item.pinned:
                items.remove(item)
                size -= len(item.data)
        if len(items) >= self.policy.limit or size > self.policy.maxBytes:
            return False
        # Decoding an image may finish after a later text transfer.
        self.items = sorted([clip, *items], key=lambda item: item.stamp, reverse=True)
        return True
