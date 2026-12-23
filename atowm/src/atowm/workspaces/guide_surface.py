"""One input-blocking layer per monitor during keyboard navigation."""

from __future__ import annotations

from typing import TYPE_CHECKING

import cairo
from atowm_common.colors import rgb

from atowm.projects import short_path
from atowm.session import outputs, sway
from atowm.session.applications import RemoteImage
from atowm.session.origins import Origin
from atowm.session.panes import Pane, window_panes
from atowm.theme import BAR_HEIGHT, chrome
from atowm.ui.bindings import Gdk, Gio, GioUnix, Gtk, Layer
from atowm.ui.motion import FEEDBACK, Transition, enabled
from atowm.ui.widgets import TextLines, box, label, optical_label, set_class
from atowm.workspaces.activity import Device
from atowm.workspaces.rail import WIDTH

if TYPE_CHECKING:
    from atowm.model import Task
    from atowm.session.shell import Shell


ARROW = "↳"
CAPTION = 260


def application(app_id: str) -> tuple[str, Gio.Icon]:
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
                return entry.get_name(), icon
    icon = Gio.ThemedIcon.new_from_names([*names, "application-x-executable-symbolic"])
    return app_id or "Application", icon


class OriginLabel(Gtk.Box):
    """A workspace elsewhere, by the number that opens it or an arrow without one."""

    def __init__(self, task: Task, name: str, style: str, spacing: int, limit: int) -> None:
        super().__init__(spacing=spacing)
        self.task = task
        self.get_style_context().add_class(style)
        self.number = label(ARROW, "originNumber")
        self.number.set_xalign(0.5)
        self.number.show()
        self.add(self.number)
        self.name = label(name, "originName", limit)
        self.add(self.name)

    def display(self, number: str) -> None:
        # A number takes the arrow's place without moving the name. Measure the
        # arrow here, once the label has its parent's font.
        self.number.set_size_request(-1, -1)
        self.number.set_text(ARROW)
        self.number.set_size_request(self.number.get_preferred_width()[1], -1)
        self.number.set_text(number or ARROW)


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
        self.captions = Gtk.Fixed()
        self.overlay.add_overlay(self.captions)
        self.origins: list[OriginLabel] = []
        self.tags: dict[OriginLabel, dict[str, int]] = {}

        # Paint our own opaque strip above the normal bar, including when
        # a fullscreen client has covered it. Never change the reserved area.
        self.heading = box(spacing=8, style="topbar")
        self.heading.get_style_context().add_class("guideTitle")
        self.heading.set_size_request(-1, BAR_HEIGHT)
        self.heading.connect("draw", chrome.topbar)
        self.heading.set_valign(Gtk.Align.START)
        self.heading.set_margin_start(left)
        self.available = geometry.width - left
        self.covered = left if rail else 0
        self.bounds = geometry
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
            visitors = {v.window["id"]: v.origin for v in ui.origins.visitors(desktop)}
            for index, pane in enumerate(self.panes):
                self.add_pane(pane, visitors.get(pane.window), self.panes[index + 1 :])
            for window in sway.windows(desktop):
                if origin := visitors.get(window["id"]):
                    self.light_tag(window, origin)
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
            project = optical_label(task.project_name, "project", 32 if remote else 24)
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

    def number(self, numbers: dict[str, str]) -> None:
        """Match the sidebar page on show. Other workspaces keep their arrow."""
        for origin in self.origins:
            origin.display(numbers.get(origin.task.id, ""))
        for tag, rect in self.tags.items():
            # Grow to the left if a shortcut is wider than the arrow it replaces.
            tag.set_size_request(-1, -1)
            width = max(rect["width"], tag.get_preferred_width()[0])
            tag.set_size_request(width, rect["height"])
            self.captions.move(
                tag, rect["x"] - self.bounds.x + rect["width"] - width, rect["y"] - self.bounds.y
            )

    def highlight(self, task: Task) -> None:
        for origin in self.origins:
            set_class(origin, "cursor", origin.task is task)

    def clear_captions(self, width: int) -> None:
        """Long titles widen the sidebar. Hide captions it would cut into."""
        for lines in self.captions.get_children():
            if isinstance(lines, TextLines):
                room = lines.get_size_request()[0]
                text = min(room, max(row.get_preferred_width()[1] for row in lines.get_children()))
                left = self.captions.child_get_property(lines, "x") + (room - text) // 2
                lines.set_visible(left >= width + 8)

    def light_tag(self, window: sway.Node, origin: Origin) -> None:
        """Repeat a title's tag above the veil, where it can take a number."""
        tag = window.get("atowm_origin")
        task = self.ui.origins.workspace(origin)
        if not tag or not tag["visible"] or not task:
            return
        rect = tag["rect"]
        light = OriginLabel(task, tag["label"], "originTag", 5, 1)
        light.name.set_hexpand(True)
        light.name.set_visible(tag["named"])
        light.name.set_no_show_all(True)
        light.show()
        light.set_size_request(rect["width"], rect["height"])
        self.captions.put(light, rect["x"] - self.bounds.x, rect["y"] - self.bounds.y)
        self.tags[light] = rect
        self.origins.append(light)

    def caption(self, app: str, origin: Origin | None) -> TextLines:
        lines = TextLines("appCaption")
        lines.add(label(app, "appName", 32))
        if not origin:
            return lines
        if task := self.ui.origins.workspace(origin):
            lines.add(OriginLabel(task, self.ui.origins.label(origin), "originLine", 6, 32))
            return lines
        # Its workspace has closed, so say where the app is running instead.
        folder = box(spacing=5)
        image = Gtk.Image.new_from_icon_name("folder-symbolic", Gtk.IconSize.MENU)
        image.set_pixel_size(12)
        folder.add(image)
        remote = origin.remote
        path = (remote.path or "~") if remote else short_path(origin.cwd)
        folder.add(label(path, "workspaceDetail", 32))
        lines.add(folder)
        if remote:
            lines.add(Device(remote, self.ui.ssh, live=False))
        else:
            lines.add(self.ui.activity.branch(origin.cwd, live=False))
        return lines

    def add_caption(
        self, pane: Pane, app: str, origin: Origin | None, y: int, above: list[Pane]
    ) -> None:
        # Center on the icon, within the part of the window that is on show.
        center = (pane.left + pane.right) // 2
        left, right = max(pane.left, self.covered), min(pane.right, self.bounds.width)
        width = min(CAPTION, 2 * min(center - left, right - center) - 16)
        if width < 72:
            return
        lines = self.caption(app, origin)
        lines.show_all()
        rows = [row for row in lines.get_children() if row.get_visible()]
        while rows and lines.get_preferred_height()[1] > pane.bottom - y - 8:
            rows.pop().destroy()
        x, bottom = center - width // 2, y + lines.get_preferred_height()[1]
        if not rows or any(
            p.left < x + width and x < p.right and p.top < bottom and y < p.bottom for p in above
        ):
            return
        for row in rows:
            row.set_halign(Gtk.Align.CENTER)
            if isinstance(row, OriginLabel):
                self.origins.append(row)
        lines.set_size_request(width, -1)
        lines.set_no_show_all(True)
        self.captions.put(lines, x, y)

    def add_pane(self, pane: Pane, origin: Origin | None, above: list[Pane]) -> None:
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
            name, icon = application(pane.app_id)
            image = Gtk.Image.new_from_gicon(icon, Gtk.IconSize.DIALOG)
        image.get_style_context().add_class("appIcon")
        image.set_pixel_size(size)
        image.set_size_request(size, size)
        image.get_accessible().set_name(name)
        top = pane.top + (height - size) // 2
        self.icons.put(image, pane.left + (width - size) // 2, top)
        self.add_caption(pane, name, origin, top + size + 8, above)
