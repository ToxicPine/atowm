"""Wire limits and report names shared by clients and the workspace broker."""

import re
from typing import Literal, TypeGuard, get_args

DISPLAY_ID = re.compile("[0-9a-f]{32}")
MAX_REQUEST_BYTES = 1024 * 1024
InactiveState = Literal["idle", "complete", "stopped", "failed"]
RunState = Literal["working", InactiveState]
Report = RunState | Literal["title", "attention", "ack"]
RUN_ACTIONS: tuple[RunState, ...] = get_args(RunState)


def valid_text(value: object) -> TypeGuard[str]:
    if not isinstance(value, str) or "\0" in value:
        return False
    # JSON escapes can represent unpaired surrogates that GTK cannot render.
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


class OutcomeUnknown(ValueError):
    """A submitted operation may already have taken effect. Never replay it blindly."""


class NotPlaced(ValueError):
    """The compositor rejected a launched process before committing its placement."""
