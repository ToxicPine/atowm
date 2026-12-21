"""Wire fields shared by the command line, controller and compositor."""

from typing import TypedDict, cast

from atowm_common.protocol import RUN_ACTIONS


class Request(TypedDict, total=False):
    op: str
    token: str
    value: str
    cwd: str
    title: str
    axis: str
    command: list[str]
    window: int
    anchor: int
    other: int
    position: str
    percent: int
    remote: bool
    fork: bool
    wait_for_tiled: bool
    x: int
    y: int
    end_x: int
    end_y: int
    button: str
    count: int
    direction: str
    steps: int
    action: str


WINDOW_OPERATIONS = (
    "focus",
    "kill",
    "fullscreen toggle",
    "floating toggle",
    "move left",
    "move right",
    "move up",
    "move down",
    "split h",
    "split v",
    "layout tabbed",
    "layout toggle split",
)


BUTTONS = ("left", "middle", "right")
DIRECTIONS = ("up", "down", "left", "right")
GESTURES = frozenset({"key", "type", "click", "drag", "scroll"})
_REQUIRED: dict[str, tuple[str, ...]] = {
    "tab": ("command",),
    "split": ("command", "axis"),
    "title": ("value",),
    "capture": ("window",),
    "click": ("window", "x", "y"),
    "drag": ("window", "x", "y", "end_x", "end_y"),
    "scroll": ("window", "x", "y", "direction", "steps"),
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
_OPTIONAL = {
    "click": {"button", "count"},
    "drag": {"button"},
    "tab": {"anchor"},
    "split": {"anchor"},
    "remember": {"command", "cwd", "title", "remote"},
    **{op: {"value"} for op in (*RUN_ACTIONS, "attention", "ack")},
}
_OPERATIONS = (
    _REQUIRED.keys() | _OPTIONAL.keys() | {"lock", "unlock", "close", "status", "tree", "windows"}
)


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
    op = fields.get("op")
    if not isinstance(op, str) or op not in _OPERATIONS:
        raise ValueError("Unknown operation")
    required = _REQUIRED.get(op, ())
    if any(name not in fields for name in required):
        raise ValueError("Incomplete request")
    allowed = {"op", "token", *required, *_OPTIONAL.get(op, ())}
    if op in ("tab", "split") and "anchor" in fields:
        allowed.update(_LAUNCH_OPTIONS)
    if fields.keys() - allowed:
        raise ValueError(f"Unexpected field for {op}")
    for name, value in fields.items():
        if name == "command":
            valid = isinstance(value, list) and all(_text(arg) for arg in value)
        elif name in ("anchor", "other", "window"):
            valid = type(value) is int and 0 < value < 2**32
        elif name in _LAUNCH_OPTIONS or name == "remote":
            valid = type(value) is bool
        elif name == "percent":
            valid = type(value) is int and 1 <= value <= 99
        elif name in ("x", "y", "end_x", "end_y"):
            valid = type(value) is int and 0 <= value < 2**31
        elif name == "count":
            valid = type(value) is int and value in (1, 2)
        elif name == "steps":
            valid = type(value) is int and 1 <= value <= 100
        elif name == "button":
            valid = value in BUTTONS
        elif name == "direction":
            valid = value in DIRECTIONS
        else:
            valid = _text(value)
        if not valid:
            raise ValueError(f"Invalid {name} field")

    req = cast(Request, fields)
    if op == "place" and req["position"] not in POSITIONS:
        raise ValueError("Invalid window position")
    if op in ("place", "swap") and req["window"] in (req.get("anchor"), req.get("other")):
        raise ValueError("Expected two different windows")
    command = req.get("command", [])
    if (command and not command[0]) or (op in ("tab", "split") and not command):
        raise ValueError("Provide an application command")
    if op == "split" and req.get("axis") not in ("horizontal", "vertical"):
        raise ValueError("Invalid split direction")
    return req
