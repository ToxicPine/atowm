"""Check decoded JSON against a literal description of its shape."""

from __future__ import annotations

from typing import Any

# A type, a tuple of alternative types, a [list] of one shape, an object by
# field name, or {str: shape} for an object with any names.
type Shape = type | tuple[type, ...] | list[Any] | dict[Any, Any]


def check(value: object, shape: Shape, name: str, *, partial: bool = False) -> None:
    """Reject wrong types and unknown fields. Also reject missing ones, unless partial."""
    if isinstance(shape, dict):
        if not isinstance(value, dict):
            raise ValueError(f"{name} must be an object")
        fields = dict.fromkeys(value, shape[str]) if str in shape else shape
        if unknown := value.keys() - fields.keys():
            raise ValueError(f"{name} has unknown fields: {', '.join(sorted(unknown))}")
        if not partial and (missing := fields.keys() - value.keys()):
            raise ValueError(f"{name} is missing fields: {', '.join(sorted(missing))}")
        for key, item in value.items():
            check(item, fields[key], f"{name}.{key}", partial=partial)
    elif isinstance(shape, list):
        if not isinstance(value, list):
            raise ValueError(f"{name} must be a list")
        for index, item in enumerate(value):
            check(item, shape[0], f"{name}[{index}]", partial=partial)
    else:
        kinds = shape if isinstance(shape, tuple) else (shape,)
        # Compare exactly. Python's bool is an int, but JSON true is not a number.
        if type(value) not in kinds:
            names = " or ".join("null" if kind is type(None) else kind.__name__ for kind in kinds)
            raise ValueError(f"{name} must be {names}, not {type(value).__name__}")
