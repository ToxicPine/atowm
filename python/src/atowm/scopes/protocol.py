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
    text: str
    key: str
    mod: list[str]
    x: int
    y: int
    button: int
    window: int
    action: str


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
        if name in ("command", "mod"):
            valid = isinstance(value, list) and all(_text(arg) for arg in value)
        elif name in ("x", "y", "button", "window"):
            valid = type(value) is int
        else:
            valid = _text(value)
        if not valid:
            raise ValueError(f"Invalid {name} field")

    req = cast(Request, fields)
    command = req.get("command", [])
    if (command and not command[0]) or (req["op"] in ("tab", "split") and not command):
        raise ValueError("Provide an application command")
    if req["op"] == "split" and req.get("axis") not in ("horizontal", "vertical"):
        raise ValueError("Invalid split direction")
    if any(mod not in ("ctrl", "alt", "shift", "logo") for mod in req.get("mod", [])):
        raise ValueError("Invalid modifier")
    return req
