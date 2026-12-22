"""Presentation of resolved shortcuts. Sway and the shell get the same keys from Nix."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

type Rows = tuple[tuple[str, str], ...]

LAUNCH = (("new", "Workspace"), ("terminal", "Terminal"), ("launcher", "Apps"))
HELP = ("help", "Help")


@dataclass(frozen=True)
class Keybindings:
    labels: Mapping[str, Sequence[str]]
    nested: bool = False

    def first(self, name: str) -> str:
        keys = self.labels.get(name)
        return keys[0] if keys else ""

    def hint(self, name: str, text: str) -> str:
        key = self.first(name)
        return f"{text}  ·  {key}" if key else text

    def legend(self) -> Rows:
        return tuple((key, title) for name, title in (*LAUNCH, HELP) if (key := self.first(name)))

    def last_workspace(self) -> str:
        keys = " or ".join(filter(None, (self.first("new"), self.first("home"))))
        return "Create another workspace first" + (f" with {keys}." if keys else ".")

    def badge(self, number: int) -> str:
        return self.first(f"workspace{number}").removeprefix("Super+")

    def rows(self, *actions: tuple[str, str]) -> Rows:
        result = []
        for name, title in actions:
            if choices := self.labels.get(name):
                # Keep short alternatives together. Give longer lists a line per key.
                joined = " or ".join(choices)
                result.append((joined if len(joined) <= 22 else "\n".join(choices), title))
        return tuple(result)


# Built into the wheel for a standalone session, including the headless test harness.
DEFAULTS = Keybindings(json.loads(Path(__file__).with_name("keybindings.json").read_text()))
