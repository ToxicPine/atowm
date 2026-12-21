"""Viewer decisions on the GTK thread, independent of GTK and the SSH transport."""

import secrets
from dataclasses import dataclass, field
from typing import Literal

from atowm_viewer.client import CloseResult, Lookup, close_result


@dataclass(frozen=True)
class CloseError:
    """An explicit refusal has a reason. An unknowable outcome does not."""

    refusal: str = ""


@dataclass
class CloseRequest:
    """One command, followed only by read-only checks for its reply."""

    key: str = field(default_factory=lambda: secrets.token_hex(16))
    phase: Literal["sending", "waiting", "checking"] = "sending"
    delay: int = 2  # Give a reconnect the first chance to return the receipt.

    def schedule(self) -> int | None:
        if self.phase != "waiting":
            return None
        self.phase = "checking"
        wait = self.delay
        self.delay = min(15, wait * 2)
        return wait


@dataclass
class Lifecycle:
    """A connection can come and go while a close request is outstanding."""

    starting: bool
    phase: Literal["opening", "live", "frozen", "reconnecting", "gone", "ended"] = "opening"
    close: Literal["queued", "accepted"] | CloseRequest | CloseError | None = None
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

    @property
    def pending(self) -> CloseRequest | None:
        return self.close if isinstance(self.close, CloseRequest) else None

    def request_close(self) -> None:
        if self.phase not in ("gone", "ended") and not self.pending:
            self.close = "queued"

    def take_close(self) -> CloseRequest | None:
        """Consume one request on a live frame. Never replay it into a save dialog."""
        if self.phase != "live" or self.close != "queued":
            return None
        self.close = CloseRequest()
        return self.close

    def reconcile(self, lookup: Lookup) -> None:
        """The attachment and the original command can finish in either order."""
        request = self.pending
        if not request or lookup.key != request.key or lookup.pending:
            return
        if lookup.refusal:
            self.replied(CloseError(lookup.refusal))
            return
        if lookup.reply and lookup.reply.get("status") in ("ok", "gone"):
            try:
                self.replied(close_result(lookup.reply))
                return
            except ValueError:
                pass
        # A missing receipt cannot overrule a reply still on its way.
        if request.phase != "sending":
            self.replied(CloseError())

    def replied(self, result: CloseResult | CloseError) -> None:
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
