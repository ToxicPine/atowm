"""Wire limits and report names shared by clients and the workspace broker."""

from typing import Literal, get_args

MAX_REQUEST_BYTES = 1024 * 1024
RunState = Literal["working", "idle", "complete", "stopped", "failed"]
Report = RunState | Literal["title", "attention", "ack"]
RUN_ACTIONS: tuple[RunState, ...] = get_args(RunState)


class OutcomeUnknown(ValueError):
    """A submitted operation may already have taken effect. Never replay it blindly."""


class NotPlaced(ValueError):
    """The compositor rejected a launched process before committing its placement."""
