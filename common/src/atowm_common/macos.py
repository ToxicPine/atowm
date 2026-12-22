"""Installed macOS applications, with the parts of Gio.DesktopAppInfo we use."""

from __future__ import annotations

import json
import shlex
import subprocess
from collections.abc import Iterator
from pathlib import Path

from gi.repository import Gio, GLib


class Application:
    def __init__(self, info: dict[str, str]) -> None:
        self.info = info

    def get_id(self) -> str:
        return self.info["id"]

    def get_name(self) -> str:
        return self.info["name"]

    get_display_name = get_name

    def get_generic_name(self) -> str:
        return self.info["category"].replace("-", " ").capitalize()

    def get_description(self) -> str:
        return self.get_generic_name()

    def get_filename(self) -> str:
        return self.info["path"]

    def get_executable(self) -> str:
        return self.info["executable"]

    def get_keywords(self) -> list[str]:
        return [self.info["id"]]

    def get_commandline(self) -> str:
        # The bridge gives each of the application's windows to Sway.
        return shlex.join(["wawona-app", "--", self.info["path"].replace("%", "%%")])

    def get_icon(self) -> Gio.Icon | None:
        return Gio.FileIcon.new(Gio.File.new_for_path(self.info["icon"])) if self.info["icon"] else None

    def get_string(self, _: str) -> None:
        return None

    def get_boolean(self, _: str) -> bool:
        return False


def artwork() -> Path:
    return Path(GLib.get_user_cache_dir()) / "atowm" / "icons"


def icon(identifier: str) -> Gio.Icon | None:
    # The catalogue already rendered these. Never block on macOS for a guide.
    files = [file for file in artwork().glob("*.png") if file.stem.rpartition("-")[0] == identifier]
    if not files:
        return None
    return Gio.FileIcon.new(Gio.File.new_for_path(str(max(files))))


def installed() -> Iterator[Application]:
    result = subprocess.run(
        ["atowm-mac", "apps", "--icons", str(artwork())], capture_output=True, check=True, timeout=60
    )
    for info in json.loads(result.stdout):
        yield Application(info)
