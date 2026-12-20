"""Report changes to the calling workspace. Each operation returns its sidebar section."""

from typing import Literal, get_args

from .ipc import request as _request

RunState = Literal["working", "idle", "complete", "stopped", "failed"]
Report = RunState | Literal["title", "attention", "ack"]
RUN_ACTIONS: tuple[RunState, ...] = get_args(RunState)


def _report(op: Report, value: str = "") -> str:
    result = _request({"op": op, "value": value}, timeout=3)
    if not isinstance(result, str):
        raise ValueError("Expected a workspace section from atowm")
    return result


def title(text: str) -> str:
    if not text.strip():
        raise ValueError("A task needs a title")
    return _report("title", text)


def status(state: RunState) -> str:
    if state not in RUN_ACTIONS:
        raise ValueError("Unknown task state")
    return _report(state)


def attention(message: str = "") -> str:
    return _report("attention", message)


def ack() -> str:
    return _report("ack")
