"""Search installed desktop applications on the focused output."""

from __future__ import annotations

from functools import lru_cache
from typing import TYPE_CHECKING

from atowm_common import macos
from atowm_common.desktop import Application, command, description, installed, keywords
from atowm_viewer.client import RemoteApp

from atowm.reading import Failed, Reading, Unavailable
from atowm.session import sway
from atowm.session.applications import LAUNCHER_SIZE, RemoteImage
from atowm.ui.bindings import Gio, GLib, Gtk
from atowm.ui.picker import Picker
from atowm.ui.widgets import TextLines, box, clipped_label

if TYPE_CHECKING:
    from atowm.session.shell import Shell


type App = Application | RemoteApp
type Entry = tuple[str, str, App]


def local_entries(remote: bool) -> tuple[Entry, ...]:
    apps = [
        (app.get_display_name().casefold(), keywords(app), app)
        for app in installed(True if remote else None)
        if not remote or app.get_commandline()
    ]
    return tuple(sorted(apps, key=lambda entry: entry[0]))


class LocalApps:
    """One immutable search index per launch context, owned by this shell."""

    def __init__(self) -> None:
        self.entries = lru_cache(maxsize=2)(local_entries)
        self.monitor = Gio.AppInfoMonitor.get()
        self.signal = self.monitor.connect("changed", lambda _: self.entries.cache_clear())

    def stop(self) -> None:
        self.monitor.disconnect(self.signal)
        self.entries.cache_clear()


def icon_for(app: Application) -> Gtk.Image:
    icon = app.get_icon()
    if isinstance(icon, Gio.FileIcon) and not icon.get_file().query_exists():
        icon = None
    if not icon or not Gtk.IconTheme.get_default().lookup_by_gicon(
        icon, LAUNCHER_SIZE, Gtk.IconLookupFlags(0)
    ):
        icon = Gio.ThemedIcon.new("application-x-executable")
    image = Gtk.Image.new_from_gicon(icon, Gtk.IconSize.DND)
    image.set_pixel_size(LAUNCHER_SIZE)
    return image


class Launcher(Picker[App]):
    batch_size = 24

    def __init__(self, ui: Shell) -> None:
        super().__init__(ui, "Launch application", "atowm-apps", "Search applications…", "Launch")
        self.task = ui.current
        self.target = self.task.remote
        self.local = ui.local_apps.entries(bool(self.target))
        self.apps = self.local
        self.remote_apps = ui.ssh.applications(self.target) if self.target else None
        if self.remote_apps:
            detach = self.remote_apps.subscribe(self.updated)
            self.window.connect("destroy", lambda _: detach())
        self.rows.set_activate_on_single_click(True)
        self.present()

    def entries(self, remote: list[RemoteApp]) -> tuple[Entry, ...]:
        apps = list(self.local)
        apps.extend((app.name.casefold(), app.search.casefold(), app) for app in remote)
        return tuple(sorted(apps, key=lambda entry: entry[0]))

    def updated(self, menu: Reading[list[RemoteApp]]) -> None:
        # Keep an open picker's selection stable during outages. A new
        # picker starts with local wrappers until discovery succeeds.
        if self.closing or isinstance(menu, Unavailable):
            return
        apps = self.entries(menu.value)
        if apps == self.apps:
            return
        selected = self.matches[self.index] if self.matches else None
        self.apps = apps
        if self.window.get_realized():
            self.rows.prune({id(app) for _, _, app in apps})
            self.filter(preserve=selected)

    def filter(self, *_: object, preserve: App | None = None) -> None:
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
        matches = prefixes + names + details
        selected = 0
        if preserve:
            for index, app in enumerate(matches):
                if type(app) is type(preserve) and app.get_id() == preserve.get_id():
                    selected = index
                    break
        self.replace(matches, empty, selected)

    def content(self, app: App) -> Gtk.Box:
        row = box(spacing=12)
        if isinstance(app, RemoteApp):
            row.add(RemoteImage(self.remote_apps, app.desktop, LAUNCHER_SIZE))
            name = app.name
            detail = f"Remote · VNC  ·  {app.detail}"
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
        if isinstance(app, RemoteApp) and self.remote_apps and self.target:
            state = self.remote_apps.current
            if isinstance(state, Unavailable):
                reason = "Waiting for remote apps. Try again shortly."
                if isinstance(state, Failed):
                    reason = state.detail or state.message
                self.notify_error(f"Could not open {app.name} on {self.target.destination}", reason)
                return
        if self.error_id:
            self.ui.notifications.remove(self.error_id)
        self.dismiss(after=lambda: self.launch(app))

    def launch(self, app: App) -> None:
        if self.task not in self.ui.catalogue.tasks:
            return
        self.ui.cancel_close(self.task)
        if isinstance(app, RemoteApp):
            self.ui.view_remote(self.task, app)
            return
        try:
            if isinstance(app, macos.Application):
                # These run once, so go to an open window instead.
                window = sway.latest(app.get_id(), sway.query("get_tree"))
                if window:
                    sway.command(f"[con_id={window['id']}] focus")
                    return
            elif not app.get_commandline():
                # Some D-Bus activatable applications have no Exec line.
                app.launch([], self.ui.window.get_display().get_app_launch_context())
                return
            self.ui.spawn(self.task, command(app), cwd=app.get_string("Path"))
        except (GLib.Error, OSError, ValueError) as exc:
            self.notify_error(f"Could not launch {app.get_display_name()}", str(exc))
