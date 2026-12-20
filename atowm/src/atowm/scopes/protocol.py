"""Wire fields shared by the command line, task controller and desktop."""

from typing import TypedDict, cast


class Request(TypedDict, total=False):
    op: str
    token: str
    value: str
    cwd: str
    title: str
    tile: str
    app: str
    axis: str
    command: list[str]
    window: int
    anchor: int
    other: int
    position: str
    percent: int
    fork: bool
    wait_for_tiled: bool
    x: int
    y: int
    action: str


_REQUIRED = {
    "capture": ("window",),
    "click": ("window", "x", "y"),
    "key": ("window", "command"),
    "type": ("window", "value"),
    "wm": ("window", "action"),
    "swap": ("window", "other"),
    "place": ("window", "anchor", "position"),
    "resize": ("window", "percent"),
}


POSITIONS = ("left", "right", "above", "below", "tab")
EDITS = frozenset({"swap", "place", "resize"})
_LAUNCH_OPTIONS = {"fork", "wait_for_tiled"}


def _text(value: object) -> bool:
    if not isinstance(value, str) or "\0" in value:
        return False
    # JSON escapes can represent unpaired surrogates that GTK cannot render.
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def parse_request(data: object) -> Request:
    """Validate the socket boundary before queueing any GTK or Sway work."""
    if not isinstance(data, dict):
        raise ValueError("Expected a request object")
    fields = dict(cast(dict[str, object], data))
    if not fields.get("op"):
        raise ValueError("Expected an operation")
    for name in ("app", "tile"):
        if fields.get(name) is None:
            fields.pop(name, None)
    for name, value in fields.items():
        if name == "command":
            valid = isinstance(value, list) and all(_text(arg) for arg in value)
        elif name in ("anchor", "other", "window"):
            valid = type(value) is int and 0 < value < 2**32
        elif name in _LAUNCH_OPTIONS:
            valid = type(value) is bool
        elif name == "percent":
            valid = type(value) is int and 1 <= value <= 99
        elif name in ("x", "y"):
            valid = type(value) is int
        else:
            valid = _text(value)
        if not valid:
            raise ValueError(f"Invalid {name} field")

    req = cast(Request, fields)
    if any(name not in req for name in _REQUIRED.get(req["op"], ())):
        raise ValueError("Incomplete window request")
    op = req["op"]
    if op in EDITS or "anchor" in req:
        if op in ("tab", "split"):
            allowed = {"anchor", "command"} | _LAUNCH_OPTIONS
            if op == "split":
                allowed.add("axis")
        elif op in EDITS:
            allowed = set(_REQUIRED[op])
        else:
            raise ValueError("Invalid native placement request")
        if fields.keys() - allowed - {"op", "token"}:
            raise ValueError("Invalid native placement request")
        if op == "place" and req["position"] not in POSITIONS:
            raise ValueError("Invalid window position")
        if op in ("place", "swap") and req["window"] in (req.get("anchor"), req.get("other")):
            raise ValueError("Expected two different windows")
    elif fields.keys() & (_LAUNCH_OPTIONS | {"other", "percent", "position"}):
        raise ValueError("Unexpected native placement option")
    command = req.get("command", [])
    if (command and not command[0]) or (req["op"] in ("tab", "split") and not command):
        raise ValueError("Provide an application command")
    if req["op"] == "split" and req.get("axis") not in ("horizontal", "vertical"):
        raise ValueError("Invalid split direction")
    return req
