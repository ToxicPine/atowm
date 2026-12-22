"""Session configuration, validated once from the file that the Nix module writes."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from atowm.clipboard.history import Policy as ClipboardPolicy
from atowm.keybindings import DEFAULTS, Keybindings
from atowm.notifications.feed import Policy as NoticePolicy
from atowm.status.topbar import BarOptions
from atowm.workspaces.presets import Preset
from atowm.workspaces.rail import Options as SidebarOptions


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

    @classmethod
    def load(cls, config: Path | None, *, nested: bool) -> Settings:
        data = json.loads(config.read_text()) if config else {}
        return cls(
            Keybindings(data.get("keybindings", DEFAULTS.labels), nested),
            ClipboardPolicy(**data.get("clipboard", {})),
            NoticePolicy(**data.get("notifications", {})),
            SidebarOptions(**data.get("sidebar", {})),
            BarOptions.from_settings(data.get("topBar", {})),
            tuple(data.get("statusItems", ())),
            data.get("workspacePresets", {}),
            data.get("defaultWorkspacePreset", {}),
        )
