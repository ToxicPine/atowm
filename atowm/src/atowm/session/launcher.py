"""Search installed desktop applications on the focused output."""

from __future__ import annotations

import secrets
from concurrent.futures import Future
from dataclasses import replace
from typing import TYPE_CHECKING

from atowm_common.desktop import command, description, installed, keywords
from atowm_viewer.client import RemoteApp, discover

from atowm.ui.bindings import Gio, GioUnix, GLib, Gtk
from atowm.ui.picker import Picker
from atowm.ui.widgets import TextLines, box, clipped_label, label

if TYPE_CHECKING:
    from atowm.session.shell import Shell


def icon_for(app: GioUnix.DesktopAppInfo) -> Gtk.Image:
    icon = app.get_icon()
    if isinstance(icon, Gio.FileIcon) and not icon.get_file().query_exists():
        icon = None
    if not icon or not Gtk.IconTheme.get_default().lookup_by_gicon(icon, 32, Gtk.IconLookupFlags(0)):
        icon = Gio.ThemedIcon.new("application-x-executable")
    image = Gtk.Image.new_from_gicon(icon, Gtk.IconSize.DND)
    image.set_pixel_size(32)
    return image


type App = GioUnix.DesktopAppInfo | RemoteApp


class Launcher(Picker[App]):
    def __init__(self, ui: Shell) -> None:
        super().__init__(ui, "Launch application", "atowm-apps", "Search applications…", "Launch")
        self.task = ui.current
        self.target = self.task.remote
        self.local: list[tuple[str, str, App]] = [
            (app.get_display_name().casefold(), keywords(app), app)
            for app in installed(True if self.target else None)
            if not self.target or app.get_commandline()
        ]
        self.apps = self.entries([])
        if self.target:
            self.status = label(f"Checking remote apps on {self.target.destination}…", "appDetail", 54)
            self.details.get_style_context().add_class("summary")
            self.details.add(self.status)
        else:
            self.rows.retain_snapshot()
        self.rows.set_activate_on_single_click(True)
        self.present()
        self.lookup()

    def entries(self, remote: list[RemoteApp]) -> list[tuple[str, str, App]]:
        # An open viewer is a local window. It remains reachable when the
        # remote app list is unknown, including just after opening the picker.
        viewing = {
            session: app
            for (target, session), (app, process) in self.ui.viewers.items()
            if target == self.target and process.poll() is None
        }
        apps = self.local.copy()
        for app in remote:
            if app.session not in viewing:
                apps.append((app.name.casefold(), app.search.casefold(), app))
        for session, app in viewing.items():
            search = f"show window reconnect {app.name} {session}"
            apps.append((app.name.casefold(), search.casefold(), replace(app, detail=session[:8])))
        return sorted(apps, key=lambda entry: entry[0])

    def lookup(self) -> None:
        if self.target and not self.closing and self.window.get_realized():
            future = self.ui.pool.submit(discover, self.target, self.ui.bars.control_path(self.target))
            future.add_done_callback(lambda f: GLib.idle_add(self.loaded, f))

    def loaded(self, future: Future[list[RemoteApp]]) -> None:
        if self.closing or not self.window.get_realized() or not self.target:
            return
        host = self.target.destination
        try:
            remote = future.result()
        except Exception as error:
            self.status.set_text(f"Remote apps unavailable on {host}")
            self.status.set_tooltip_text(str(error))
            remote = []
        else:
            self.status.set_text(f"Connected to {host}")
            self.status.set_tooltip_text(self.task.project)
        # Keep only one lookup in flight. Drop stale sessions on an outage.
        GLib.timeout_add_seconds(10, self.lookup)
        apps = self.entries(remote)
        if apps == self.apps:
            return
        selected = self.matches[self.index] if self.matches else None
        self.apps = apps
        self.filter()
        if selected in self.matches:
            self.select(self.matches.index(selected))

    def filter(self, *_: object) -> None:
        query = self.entry.get_text().strip().casefold()
        words = query.split()
        prefixes, names, details = [], [], []
        for name, text, app in self.apps:
            if name.startswith(query):
                prefixes.append(app)
            elif all(word in name for word in words):
                names.append(app)
            elif all(word in text for word in words):
                details.append(app)
        empty = "No matching applications" if self.apps else "No applications found"
        self.replace(prefixes + names + details, empty)

    def content(self, app: App) -> Gtk.Box:
        row = box(spacing=12)
        if isinstance(app, RemoteApp):
            row.add(Gtk.Image.new_from_icon_name("computer-symbolic", Gtk.IconSize.DND))
            name = app.name
            prefix = "Reconnect" if app.session else "Remote · VNC"
            if self.target and (self.target, app.session) in self.ui.viewers:
                prefix = "Show window"
            detail = f"{prefix}  ·  {app.detail}"
        else:
            row.add(icon_for(app))
            name, detail = app.get_display_name(), description(app)
            if self.target:
                detail = f"Local · SSH backend  ·  {detail}"
        text = TextLines()
        text.add(clipped_label(name, "taskTitle", 48))
        text.add(clipped_label(" ".join(detail.split()), "appDetail", 60))
        row.pack_start(text, True, True, 0)
        return row

    def accept(self) -> None:
        if not self.matches or self.closing:
            return
        app = self.matches[self.index]
        self.dismiss(after=lambda: self.launch(app))

    def launch(self, app: App) -> None:
        if self.task not in self.ui.catalogue.tasks:
            return
        if isinstance(app, RemoteApp):
            assert self.target
            session = app.session or secrets.token_hex(16)
            argv = ["atowm-viewer", "--", self.task.project, session, app.name]
            if not app.session:
                argv.append(app.desktop)
            self.ui.spawn(self.task, argv, viewer=replace(app, session=session))
            return
        try:
            if app.get_commandline():
                self.ui.spawn(self.task, command(app), cwd=app.get_string("Path"))
            else:
                # Some D-Bus activatable applications have no Exec line.
                app.launch([], self.ui.window.get_display().get_app_launch_context())
        except (GLib.Error, ValueError) as exc:
            self.notify_error(f"Could not launch {app.get_display_name()}", str(exc))
