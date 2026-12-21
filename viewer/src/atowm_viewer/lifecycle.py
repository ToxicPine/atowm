"""Viewer decisions on the GTK thread, independent of GTK and the SSH transport."""

from dataclasses import dataclass
from typing import Literal

from atowm_viewer.client import CloseResult


@dataclass(frozen=True)
class Unconfirmed:
    detail: str


@dataclass
class Lifecycle:
    """A connection can come and go while a close request is outstanding."""

    starting: bool
    phase: Literal["opening", "live", "frozen", "reconnecting", "gone", "ended"] = "opening"
    close: Literal["queued", "sending", "accepted"] | Unconfirmed | None = None
    delay: int = 1

    def retry(self, pending: bool) -> int:
        if self.starting and pending:
            self.phase = "opening"
            self.delay = 1
        else:
            self.phase = "reconnecting"
        wait = self.delay
        self.delay = min(15, wait * 2)
        return wait

    def live(self) -> None:
        self.phase = "live"
        self.starting = False
        self.delay = 1

    def request_close(self) -> None:
        if self.phase not in ("gone", "ended") and self.close != "sending":
            self.close = "queued"

    def take_close(self) -> bool:
        """Consume one request on a live frame. Never replay it into a save dialog."""
        if self.phase != "live" or self.close != "queued":
            return False
        self.close = "sending"
        return True

    def replied(self, result: CloseResult | Unconfirmed) -> None:
        if result == "gone":
            self.phase = "gone"
            self.close = "accepted"
        elif result == "last":
            self.close = "accepted"
        elif result == "other":
            # Closing one of several windows can't explain a later display loss.
            self.close = None
        else:
            self.close = result

    @property
    def expected(self) -> bool:
        return self.close in ("queued", "accepted")
