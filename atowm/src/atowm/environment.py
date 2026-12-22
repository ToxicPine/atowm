"""The only core module that reads the process environment.

It is captured once, and `atowm session` validates it before loading GTK. The
session then passes on typed values. Ruff rejects environment reads elsewhere.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

INHERITED: Mapping[str, str] = dict(os.environ)
# For tools whose output is parsed. Translations and decimal commas would break it.
UNTRANSLATED: Mapping[str, str] = {**INHERITED, "LC_ALL": "C"}
HOME = Path.home()

_LOGIN_ANIMATION = "ATOWM_LOGIN_ANIMATION"


def _flag(variables: Mapping[str, str], name: str) -> bool:
    value = variables.get(name, "")
    if value not in ("", "0", "1"):
        raise ValueError(f"{name} must be 0 or 1, not {value!r}")
    return value == "1"


def _absolute(name: str, value: str) -> Path:
    path = Path(value)
    if not path.is_absolute():
        raise ValueError(f"{name} must be an absolute path, not {value!r}")
    return path


@dataclass(frozen=True)
class Environment:
    """Everything a desktop session needs from the process that started it."""

    applications: Mapping[str, str]
    runtime: Path
    state: Path
    compositor: str
    nested: bool = False
    login_animation: bool = False

    @classmethod
    def read(cls, variables: Mapping[str, str] = INHERITED) -> Environment:
        for name in ("XDG_RUNTIME_DIR", "SWAYSOCK"):
            if not variables.get(name):
                raise ValueError(f"{name} is not set. Start atowm session inside Sway")
        runtime = _absolute("XDG_RUNTIME_DIR", variables["XDG_RUNTIME_DIR"])
        if not runtime.is_dir():
            raise ValueError(f"XDG_RUNTIME_DIR is not a directory: {runtime}")
        compositor = _absolute("SWAYSOCK", variables["SWAYSOCK"])
        if not compositor.is_socket():
            raise ValueError(f"SWAYSOCK is not a socket: {compositor}")
        state = variables.get("XDG_STATE_HOME") or str(HOME / ".local/state")
        return cls(
            # The entrance belongs to this start, not to shells started later.
            {k: v for k, v in variables.items() if k != _LOGIN_ANIMATION},
            runtime,
            _absolute("XDG_STATE_HOME", state) / "atowm",
            str(compositor),
            _flag(variables, "ATOWM_NESTED"),
            _flag(variables, _LOGIN_ANIMATION),
        )
