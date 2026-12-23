"""Session configuration, validated once from the file that the Nix module writes."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from atowm.autocomplete import Autocomplete
from atowm.clipboard.history import Policy as ClipboardPolicy
from atowm.keybindings import DEFAULTS, Keybindings
from atowm.notifications.feed import Policy as NoticePolicy
from atowm.schema import Shape, check
from atowm.status.topbar import BarOptions
from atowm.workspaces.action_server import ActionOptions
from atowm.workspaces.presets import Preset
from atowm.workspaces.rail import Options as SidebarOptions

_WINDOW: Shape = {
    "localApp": str,
    "localCommand": [str],
    "remoteApp": str,
    "remoteCommand": [str],
    "rightOf": int,
    "below": int,
    "tabWith": int,
    "size": int,
}
_FILE: Shape = {
    "keybindings": {str: [str]},
    "takeAction": {"enable": bool, "codexHome": (str, type(None)), "profile": (str, type(None))},
    "autocomplete": {
        "codexHome": (str, type(None)),
        "model": str,
        "reasoningEffort": str,
        "debounceMs": int,
        "minConfidence": (int, float),
        "timeoutSeconds": int,
    },
    "clipboard": {"enable": bool, "limit": int, "maxBytes": int, "minutes": int, "images": bool},
    "notifications": {"visible": int, "limit": int, "timeout": int},
    "sidebar": {"maxDockedRows": int, "showToggleButton": bool, "showShortcutHints": bool},
    "topBar": {
        "keyboard": {"enable": bool},
        "clock": {"enable": bool, "showDate": bool},
        "battery": {"enable": bool, "showPercentage": bool},
        "tray": {"enable": bool, "maxIcons": (int, type(None))},
    },
    "statusItems": [str],
    "workspacePresets": {str: {"local": [_WINDOW], "remote": [_WINDOW]}},
    "defaultWorkspacePreset": {"local": (str, type(None)), "remote": (str, type(None))},
}


@dataclass(frozen=True)
class Settings:
    keys: Keybindings = DEFAULTS
    clipboard: ClipboardPolicy = ClipboardPolicy()
    notifications: NoticePolicy = NoticePolicy()
    sidebar: SidebarOptions = SidebarOptions()
    bar: BarOptions = BarOptions()
    status_items: tuple[str, ...] = ()
    presets: Mapping[str, Preset] = field(default_factory=dict)
    default_presets: Mapping[str, str | None] = field(default_factory=dict)
    autocomplete: Autocomplete = Autocomplete()
    take_action: ActionOptions = ActionOptions(enable=bool(DEFAULTS.first("takeAction")))

    @classmethod
    def load(cls, config: Path | None, *, nested: bool) -> Settings:
        if config is None:
            return cls._parse({}, nested)
        try:
            data = json.loads(config.read_text())
            check(data, _FILE, "settings", partial=True)
            return cls._parse(data, nested)
        except ValueError as error:
            raise ValueError(f"Cannot use settings from {config}: {error}") from error

    @classmethod
    def _parse(cls, data: dict[str, Any], nested: bool) -> Settings:
        return cls(
            Keybindings(data.get("keybindings", DEFAULTS.labels), nested),
            ClipboardPolicy(**data.get("clipboard", {})),
            NoticePolicy(**data.get("notifications", {})),
            SidebarOptions(**data.get("sidebar", {})),
            BarOptions.from_settings(data.get("topBar", {})),
            tuple(data.get("statusItems", ())),
            data.get("workspacePresets", {}),
            data.get("defaultWorkspacePreset", {}),
            Autocomplete(**data.get("autocomplete", {})),
            ActionOptions(**data["takeAction"]) if "takeAction" in data else cls.take_action,
        )
