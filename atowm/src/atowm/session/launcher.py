"""Search installed desktop applications on the focused output."""

from __future__ import annotations

from concurrent.futures import Future
from typing import TYPE_CHECKING

from atowm_common.desktop import command, description, installed, keywords
from atowm_viewer.client import RemoteApp, RequestError, discover

from atowm.ui.bindings import Gio, GioUnix, GLib, Gtk
from atowm.ui.picker import Picker
from atowm.ui.widgets import TextLines, box, clipped_label, label

if TYPE_CHECKING:
    from atowm.session.shell import Shell


type App = GioUnix.DesktopAppInfo | RemoteApp


def icon_for(app: App) -> Gtk.Image:
    icon = Gio.ThemedIcon.new("computer-symbolic") if isinstance(app, RemoteApp) else app.get_icon()
    if isinstance(icon, Gio.FileIcon) and not icon.get_file().query_exists():
        icon = None
    if not icon or not Gtk.IconTheme.get_default().lookup_by_gicon(icon, 32, Gtk.IconLookupFlags(0)):
        icon = Gio.ThemedIcon.new("application-x-executable")
    image = Gtk.Image.new_from_gicon(icon, Gtk.IconSize.DND)
    image.set_pixel_size(32)
    return image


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
        self.refresh_timer = 0
        if self.target:
            self.window.connect("destroy", self.stop_refresh)
            self.status = label(f"Checking remote apps on {self.target.destination}…", "appDetail", 54)
            self.details.get_style_context().add_class("summary")
            self.details.add(self.status)
        else:
            self.rows.retain_snapshot(self.window)
        self.rows.set_activate_on_single_click(True)
        self.present()
        self.lookup()

    def entries(self, remote: list[RemoteApp]) -> list[tuple[str, str, App]]:
        apps = self.local.copy()
        apps.extend((app.name.casefold(), app.search.casefold(), app) for app in remote)
        return sorted(apps, key=lambda entry: entry[0])

    def stop_refresh(self, *_: object) -> None:
        if self.refresh_timer:
            GLib.source_remove(self.refresh_timer)
            self.refresh_timer = 0

    def lookup(self) -> None:
        self.refresh_timer = 0
        if self.target and not self.closing and self.window.get_realized():
            future = self.ui.pool.submit(discover, self.target, self.ui.ssh.control_path(self.target))
            future.add_done_callback(lambda f: GLib.idle_add(self.loaded, f))

    def loaded(self, future: Future[list[RemoteApp]]) -> None:
        if self.closing or not self.window.get_realized() or not self.target:
            return
        host = self.target.destination
        try:
            remote = future.result()
        except Exception as error:
            summary = error.summary if isinstance(error, RequestError) else "Remote apps unavailable"
            self.status.set_text(f"{summary} · {host}")
            self.status.set_tooltip_text(str(error))
            remote = []
        else:
            self.status.set_text(f"Connected to {host}")
            self.status.set_tooltip_text(self.task.project)
        # Keep only one lookup in flight. Drop stale apps on an outage.
        if not self.refresh_timer:
            self.refresh_timer = GLib.timeout_add_seconds(10, self.lookup)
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
        row.add(icon_for(app))
        if isinstance(app, RemoteApp):
            name = app.name
            detail = f"Remote · VNC  ·  {app.detail}"
        else:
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
            self.ui.view_remote(self.task, app)
            return
        try:
            if app.get_commandline():
                self.ui.spawn(self.task, command(app), cwd=app.get_string("Path"))
            else:
                # Some D-Bus activatable applications have no Exec line.
                app.launch([], self.ui.window.get_display().get_app_launch_context())
        except (GLib.Error, ValueError) as exc:
            self.notify_error(f"Could not launch {app.get_display_name()}", str(exc))
