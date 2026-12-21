"""Viewer decisions on the GTK thread, independent of GTK and the SSH transport."""

import secrets
from dataclasses import dataclass
from typing import Literal

from atowm_viewer.client import CloseResult, Lookup, close_result


@dataclass(frozen=True)
class CloseError:
    """An explicit refusal has a reason. An unknowable outcome does not."""

    refusal: str = ""


@dataclass
class Lifecycle:
    """A connection can come and go while a close request is outstanding."""

    starting: bool
    phase: Literal["opening", "live", "frozen", "reconnecting", "gone", "ended"] = "opening"
    close: Literal["queued", "sending", "checking", "accepted"] | CloseError | None = None
    key: str = ""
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
        if self.phase not in ("gone", "ended") and self.close not in ("sending", "checking"):
            self.close = "queued"

    def take_close(self) -> str | None:
        """Consume one request on a live frame. Never replay it into a save dialog."""
        if self.phase != "live" or self.close != "queued":
            return None
        self.close = "sending"
        self.key = secrets.token_hex(16)
        return self.key

    def reconcile(self, lookup: Lookup) -> None:
        """The attachment and the original command can finish in either order."""
        if lookup.key != self.key or lookup.pending:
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
        if self.close == "checking":
            self.replied(CloseError())

    def replied(self, result: CloseResult | CloseError | None) -> None:
        if result is None:
            self.close = "checking"
            return
        self.key = ""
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
