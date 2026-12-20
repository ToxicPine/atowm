"""Search installed desktop applications on the focused output."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

from atowm.model import DEFAULT_TERMINAL
from atowm.ui.bindings import Gdk, Gio, GioUnix, GLib, Gtk
from atowm.ui.picker import Picker
from atowm.ui.widgets import box, clipped_label

if TYPE_CHECKING:
    from atowm.session.shell import Shell


def command(app: GioUnix.DesktopAppInfo) -> list[str]:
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


def icon_for(app: GioUnix.DesktopAppInfo) -> Gtk.Image:
    icon = app.get_icon()
    if isinstance(icon, Gio.FileIcon) and not icon.get_file().query_exists():
        icon = None
    if not icon or not Gtk.IconTheme.get_default().lookup_by_gicon(icon, 32, Gtk.IconLookupFlags(0)):
        icon = Gio.ThemedIcon.new("application-x-executable")
    image = Gtk.Image.new_from_gicon(icon, Gtk.IconSize.DND)
    image.set_pixel_size(32)
    return image


class Launcher(Picker[GioUnix.DesktopAppInfo]):
    def __init__(self, ui: Shell) -> None:
        super().__init__(ui, "Launch application", "atowm-apps", "Search applications…", "Launch")
        self.task = ui.current
        self.apps = sorted(
            (
                a
                for a in Gio.AppInfo.get_all()
                if isinstance(a, GioUnix.DesktopAppInfo) and a.should_show()
            ),
            key=lambda a: a.get_display_name().casefold(),
        )
        self.rows.set_activate_on_single_click(True)
        self.present(centered=True)

    def key(self, win: Gtk.Window, event: Gdk.EventKey) -> bool:
        key = event.keyval
        shortcuts = (
            Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.MOD1_MASK | Gdk.ModifierType.SUPER_MASK
        )
        if not event.state & shortcuts:
            if key in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
                if win.get_focus() == self.entry:
                    self.close.grab_focus()
                else:
                    self.entry.grab_focus_without_selecting()
                return True
            if win.get_focus() == self.close and key in (
                Gdk.KEY_Return,
                Gdk.KEY_KP_Enter,
                Gdk.KEY_space,
                Gdk.KEY_KP_Space,
            ):
                self.dismiss()
                return True
            if win.get_focus() != self.entry and chr(Gdk.keyval_to_unicode(key)).isprintable():
                # Let GTK deliver the first character without replacing the existing query.
                self.entry.grab_focus_without_selecting()
        return super().key(win, event)

    def filter(self, *_: object) -> None:
        query = self.entry.get_text().strip().casefold()
        words = query.split()
        prefixes, names, details = [], [], []
        for app in self.apps:
            name = app.get_display_name().casefold()
            if name.startswith(query):
                prefixes.append(app)
            elif all(word in name for word in words):
                names.append(app)
            else:
                text = " ".join(
                    [
                        name,
                        app.get_generic_name() or "",
                        app.get_description() or "",
                        Path(app.get_executable() or "").name,
                        *app.get_keywords(),
                    ]
                ).casefold()
                if all(word in text for word in words):
                    details.append(app)
        empty = "No matching applications" if self.apps else "No applications found"
        self.replace(prefixes + names + details, empty)

    def content(self, app: GioUnix.DesktopAppInfo) -> Gtk.Box:
        row = box(spacing=12)
        row.add(icon_for(app))
        text = box(True, 3)
        text.add(clipped_label(app.get_display_name(), "taskTitle", 48))
        detail = app.get_description() or app.get_generic_name() or app.get_id() or ""
        text.add(clipped_label(" ".join(detail.split()), "project", 60))
        row.pack_start(text, True, True, 0)
        return row

    def accept(self) -> None:
        if not self.matches or self.closing:
            return
        app = self.matches[self.index]
        self.dismiss(after=lambda: self.launch(app))

    def launch(self, app: GioUnix.DesktopAppInfo) -> None:
        if self.task and self.task not in self.ui.catalogue.tasks:
            return
        try:
            if app.get_commandline():
                self.ui.spawn(self.task, command(app), cwd=app.get_string("Path"))
            else:
                # Some D-Bus activatable applications have no Exec line.
                app.launch([], self.ui.window.get_display().get_app_launch_context())
        except (GLib.Error, ValueError) as exc:
            self.ui.dialog(f"Could not launch {app.get_display_name()}\n{exc}")
