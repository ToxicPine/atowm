"""Installed applications, shared by the local launcher and headless SSH helper."""

from __future__ import annotations

import re
import sys
from collections.abc import Iterator
from pathlib import Path

import gi

from atowm_common import DEFAULT_TERMINAL, macos

gi.require_version("GioUnix", "2.0")
from gi.repository import Gio, GioUnix, GLib

BACKEND = "X-Atowm-RemoteBackend"

type Application = GioUnix.DesktopAppInfo | macos.Application


def installed(backend: bool | None = None) -> Iterator[Application]:
    if sys.platform == "darwin":
        # Bundles cannot declare an SSH backend.
        if not backend:
            yield from macos.installed()
        return
    for app in Gio.AppInfo.get_all():
        if isinstance(app, GioUnix.DesktopAppInfo) and app.should_show():
            if backend is None or app.get_boolean(BACKEND) == backend:
                yield app


def icon(app_id: str) -> Gio.Icon | None:
    """Artwork for a Wayland app ID, which normally names its desktop file or bundle."""
    if sys.platform == "darwin":
        return macos.icon(app_id)
    for candidate in dict.fromkeys((app_id, app_id.lower())):
        try:
            entry = GioUnix.DesktopAppInfo.new(candidate + ".desktop")
        except TypeError:  # PyGObject raises when no desktop file is installed.
            continue
        if entry and (found := entry.get_icon()):
            return found
    return None


def keywords(app: Application) -> str:
    return " ".join(
        (
            app.get_display_name(),
            app.get_generic_name() or "",
            app.get_description() or "",
            Path(app.get_executable() or "").name,
            *app.get_keywords(),
        )
    ).casefold()


def description(app: Application) -> str:
    return app.get_description() or app.get_generic_name() or app.get_id() or ""


def command(app: Application) -> list[str]:
    # Shell.spawn needs the actual child PID for window placement and grants.
    # Split before expanding so a translated name or filename stays one argument.
    _, args = GLib.shell_parse_argv(app.get_commandline() or "")
    fields = {"%c": app.get_name(), "%k": app.get_filename() or "", "%%": "%"}
    argv = []
    for arg in args:
        if arg == "%i":
            if icon := app.get_string("Icon"):
                argv.extend(["--icon", icon])
            continue
        # No files or URLs were supplied. Omit their placeholders and deprecated codes.
        value = re.sub(r"%[%a-zA-Z]", lambda m: fields.get(m[0], ""), arg)
        if value or not arg:
            argv.append(value)
    if not argv:
        raise ValueError("Missing application command")
    return [DEFAULT_TERMINAL, "--", *argv] if app.get_boolean("Terminal") else argv
