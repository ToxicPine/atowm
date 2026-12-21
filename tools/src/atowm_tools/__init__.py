"""Claim the calling workspace and report activity from its controller."""

from atowm_common.protocol import RUN_ACTIONS, Report, RunState

from .ipc import request as _request

__all__ = [
    "RUN_ACTIONS",
    "Report",
    "RunState",
    "ack",
    "attention",
    "lock",
    "refresh_apps",
    "status",
    "title",
    "unlock",
]


def lock() -> None:
    """Claim control for the lifetime of this application or until unlock()."""
    _request({"op": "lock"}, timeout=3)


def unlock() -> None:
    """Give up control without closing the application."""
    _request({"op": "unlock"}, timeout=3)


def refresh_apps() -> None:
    """Schedule a refresh of this SSH workspace's remote applications and icons."""
    _request({"op": "refresh-apps"}, timeout=3)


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
