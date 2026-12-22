"""One input-blocking layer per monitor during keyboard navigation."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import cairo
from atowm_common.colors import rgb

from atowm.session import outputs, sway
from atowm.session.applications import RemoteImage
from atowm.session.targets import Pane, window_panes
from atowm.theme import BAR_HEIGHT, chrome
from atowm.ui.bindings import Gdk, Gio, GioUnix, Gtk, Layer
from atowm.ui.motion import FEEDBACK, Transition, enabled
from atowm.ui.widgets import box, optical_label
from atowm.workspaces.rail import WIDTH

if TYPE_CHECKING:
    from atowm.model import Task
    from atowm.session.shell import Shell


def application_icon(app_id: str) -> Gio.Icon:
    # Wayland app IDs normally identify desktop files. Only look up installed
    # entries, never interpret a client-provided ID as an icon file path.
    names = []
    if app_id and "/" not in app_id:
        name = app_id.removesuffix(".desktop")
        for candidate in dict.fromkeys((name, name.lower())):
            names.append(candidate)
            try:
                entry = GioUnix.DesktopAppInfo.new(candidate + ".desktop")
            except TypeError:  # PyGObject raises when no desktop file is installed.
                continue
            if entry and (icon := entry.get_icon()):
                return icon
    return Gio.ThemedIcon.new_from_names([*names, "application-x-executable-symbolic"])


class GuideSurface(Gtk.Window):
    def __init__(
        self,
        ui: Shell,
        monitor: Gdk.Monitor,
        tree: sway.Node,
        focused: sway.Node,
        workspaces: list[Task],
        *,
        rail: bool,
    ) -> None:
        super().__init__(decorated=False)
        self.ui = ui
        self.set_name("guide")
        self.set_visual(self.get_screen().get_rgba_visual())
        Layer.init_for_window(self)
        Layer.set_namespace(self, "atowm-guide")
        outputs.place(self, monitor)
        Layer.set_layer(self, Layer.Layer.OVERLAY)
        Layer.set_keyboard_mode(self, Layer.KeyboardMode.NONE)
        Layer.set_exclusive_zone(self, -1)
        for edge in (Layer.Edge.LEFT, Layer.Edge.TOP, Layer.Edge.BOTTOM, Layer.Edge.RIGHT):
            Layer.set_anchor(self, edge, True)

        geometry = monitor.get_geometry()
        bar = ui.bars.views[monitor]
        origin = geometry.width - bar.window.get_allocated_width()
        left = WIDTH if rail else origin
        self.overlay = Gtk.Overlay()
        self.add(self.overlay)
        self.shade = cairo.Region()
        backdrop = Gtk.DrawingArea()
        backdrop.connect("draw", self.draw_shade)
        self.overlay.add(backdrop)
        # An icon centered off screen must not enlarge the guide.
        self.icons = Gtk.Fixed()
        self.overlay.add_overlay(self.icons)

        # Paint our own opaque strip above the normal bar, including when
        # a fullscreen client has covered it. Never change the reserved area.
        self.heading = box(spacing=8, style="topbar")
        self.heading.get_style_context().add_class("guideTitle")
        self.heading.set_size_request(-1, BAR_HEIGHT)
        self.heading.connect("draw", chrome.topbar)
        self.heading.set_valign(Gtk.Align.START)
        self.heading.set_margin_start(left)
        self.available = geometry.width - left
        self.overlay.add_overlay(self.heading)

        self.panes: list[Pane] = []
        for desktop in sway.nodes(tree):
            if desktop["type"] != "workspace" or desktop["name"] not in ui.visible:
                continue
            rect = desktop["rect"]
            if not (
                geometry.x <= rect["x"] < geometry.x + geometry.width
                and geometry.y <= rect["y"] < geometry.y + geometry.height
            ):
                continue
            if not rail:
                for task in workspaces:
                    if sway.workspace(task) == desktop["name"]:
                        self.identify(task)
                        break
            self.shade_frames(desktop, geometry.x, geometry.y)
            self.panes = window_panes(desktop, {"x": geometry.x, "y": geometry.y}, focused)
            for pane in self.panes:
                self.add_pane(pane)
            break

    def reveal(self) -> None:
        self.show_all()
        if enabled(self.ui.catalogue):
            self.overlay.set_opacity(0)
            Transition(self.overlay, self.overlay.set_opacity).play(1, FEEDBACK)

    def identify(self, task: Task, index: int | None = None) -> None:
        for child in self.heading.get_children():
            child.destroy()
        state = self.ui.activity.status(task, show_time=False)
        # Keep the title aligned while browsing tasks with and without a status.
        state.set_size_request(14, -1)
        self.heading.add(state)
        name = optical_label(task.title, "taskTitle", 48)
        self.heading.add(name)
        if task.project and self.available >= 220:
            folder = Gtk.Image.new_from_icon_name("folder-symbolic", Gtk.IconSize.MENU)
            folder.set_pixel_size(14)
            folder.get_style_context().add_class("project")
            folder.set_margin_start(6)
            self.heading.add(folder)
            remote = task.remote
            path = (remote.path or "~") if remote else (Path(task.project).name or "/")
            project = optical_label(path, "project", 32 if remote else 24)
            self.heading.add(project)
            if self.available >= 340 and not remote:
                branch = self.ui.activity.branch(task.cwd, live=False)
                branch.set_margin_start(6)
                branch.set_spacing(self.heading.get_spacing())
                self.heading.add(branch)
        if index is not None:
            number = optical_label(self.ui.keys.badge(index % 9 + 1), "workspaceNumber")
            self.heading.pack_end(number, False, False, 0)
        self.heading.show_all()

    def draw_shade(self, _: Gtk.DrawingArea, cr: cairo.Context) -> None:
        # Paint overlapping panes once, leaving gaps and empty desktops clear.
        Gdk.cairo_region(cr, self.shade)
        cr.set_source_rgba(*rgb("scrim"), 0.62)
        cr.fill()

    def shade_frames(self, desktop: sway.Node, x: int, y: int) -> None:
        for node in sway.nodes(desktop):
            if node.get("pid") and node.get("visible"):
                # Sway includes the borders in rect, but excludes the title bar.
                title = node["deco_rect"]["height"]
            elif node["layout"] in ("tabbed", "stacked") and any(
                child.get("visible") for tile in node["nodes"] for child in sway.nodes(tile)
            ):
                # These groups have no internal gaps and share a title strip.
                title = 0
            else:
                continue
            r = node["rect"]
            self.shade.union(
                cairo.RectangleInt(r["x"] - x, r["y"] - y - title, r["width"], r["height"] + title)
            )

    def add_pane(self, pane: Pane) -> None:
        # Icons and navigation badges stay anchored to the client area.
        width, height = pane.right - pane.left, pane.bottom - pane.top
        size = min(72, width // 2, height // 2)
        if size < 12:
            return
        # Use only the SSH endpoint that owns this viewer, even after a move.
        for app, process in self.ui.viewers.values():
            if process.pid == pane.pid and process.poll() is None:
                name = app.name
                image = RemoteImage(self.ui.ssh.applications(app.target), app.desktop, size)
                break
        else:
            name = pane.app_id
            image = Gtk.Image.new_from_gicon(application_icon(pane.app_id), Gtk.IconSize.DIALOG)
        image.get_style_context().add_class("appIcon")
        image.set_pixel_size(size)
        image.set_size_request(size, size)
        image.get_accessible().set_name(name or "Application")
        self.icons.put(image, pane.left + (width - size) // 2, pane.top + (height - size) // 2)
