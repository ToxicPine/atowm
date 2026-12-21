"""Search installed desktop applications on the focused output."""

from __future__ import annotations

from typing import TYPE_CHECKING

from atowm_common.desktop import command, description, installed, keywords
from atowm_viewer.client import RemoteApp

from atowm.reading import Failed, Reading, Unavailable
from atowm.session.applications import RemoteImage
from atowm.ui.bindings import Gio, GioUnix, GLib, Gtk
from atowm.ui.picker import Picker
from atowm.ui.widgets import TextLines, box, clipped_label, label

if TYPE_CHECKING:
    from atowm.session.shell import Shell


type App = GioUnix.DesktopAppInfo | RemoteApp


def icon_for(app: GioUnix.DesktopAppInfo) -> Gtk.Image:
    icon = app.get_icon()
    if isinstance(icon, Gio.FileIcon) and not icon.get_file().query_exists():
        icon = None
    if not icon or not Gtk.IconTheme.get_default().lookup_by_gicon(icon, 32, Gtk.IconLookupFlags(0)):
        icon = Gio.ThemedIcon.new("application-x-executable")
    image = Gtk.Image.new_from_gicon(icon, Gtk.IconSize.DND)
    image.set_pixel_size(32)
    return image


class Launcher(Picker[App]):
    batch_size = 24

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
        self.remote_apps = ui.ssh.applications(self.target) if self.target else None
        if self.target:
            self.status = label(f"Checking remote apps on {self.target.destination}…", "appDetail", 54)
            self.details.get_style_context().add_class("summary")
            self.details.add(self.status)
            if menu := self.remote_apps:
                detach = menu.menu(self.target).subscribe(self.updated)
                self.window.connect("destroy", lambda _: detach())
            else:
                self.status.set_text(f"SSH connection unavailable · {self.target.destination}")
        self.rows.retain_snapshot(self.window)
        self.rows.set_activate_on_single_click(True)
        self.present()

    def entries(self, remote: list[RemoteApp]) -> list[tuple[str, str, App]]:
        apps = self.local.copy()
        apps.extend((app.name.casefold(), app.search.casefold(), app) for app in remote)
        return sorted(apps, key=lambda entry: entry[0])

    def updated(self, menu: Reading[list[RemoteApp]]) -> None:
        if self.closing or not self.target:
            return
        host = self.target.destination
        if isinstance(menu, Failed):
            self.status.set_text(f"{menu.message} · {host}")
            self.status.set_tooltip_text(menu.detail or menu.message)
        elif isinstance(menu, Unavailable):
            self.status.set_text(f"Checking remote apps on {host}…")
            self.status.set_tooltip_text(None)
        else:
            self.status.set_text(f"Connected to {host}")
            self.status.set_tooltip_text(self.task.project)
        apps = self.entries([] if isinstance(menu, Unavailable) else menu.value)
        if apps == self.apps:
            return
        selected = self.matches[self.index] if self.matches else None
        self.apps = apps
        if self.window.get_realized():
            self.filter(preserve=selected)
            self.rows.prune({id(app) for _, _, app in apps})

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
            row.add(RemoteImage(self.remote_apps, app.desktop, 32))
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
