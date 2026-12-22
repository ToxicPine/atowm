"""Reattach surviving displays, scoped to the current SSH login or all known logins."""

from __future__ import annotations

import weakref
from collections import Counter
from concurrent.futures import Future
from typing import TYPE_CHECKING

from atowm_viewer import Target
from atowm_viewer.client import RemoteSession, RequestError, Scan, sessions

from atowm.keybindings import Rows
from atowm.model import Task, remote_project, uid
from atowm.ui import glyphs
from atowm.ui.bindings import Gdk, GLib, Gtk, Pango
from atowm.ui.picker import Picker
from atowm.ui.widgets import ALT, SHIFT, SHORTCUTS, TextLines, box, clipped_label, label, watch_modifiers
from atowm.workspaces.activity import Device, remote_path

if TYPE_CHECKING:
    from atowm.session.shell import Shell


def order(window: RemoteSession) -> tuple[str, int, str, str, str]:
    target = window.target
    return target.destination, target.port or 0, target.path, window.name.casefold(), window.session


class SessionRow(Gtk.Box):
    def __init__(self, item: RemoteSession, show_path: bool) -> None:
        super().__init__(spacing=12)
        self.item = item
        columns = box(spacing=12)
        columns.set_homogeneous(True)
        columns.add(clipped_label(item.name, "taskTitle", 22 if show_path else 44))
        if show_path:
            columns.add(remote_path(item.target, "appDetail", 26))
        self.pack_start(columns, True, True, 0)
        self.add(label(item.session[:8], "savedTime"))


class Recovery(Picker[RemoteSession]):
    def __init__(self, ui: Shell, task: Task) -> None:
        self.project = task.remote
        self.destinations = self.workspaces(ui)
        search = (
            "Search by app, folder or ID…" if self.project else "Search by app, device, folder or ID…"
        )
        super().__init__(ui, "Recover remote windows", "atowm-recover", search, "Recover")
        self.expanded = False
        self.other_count = 0
        self.scan = Scan()
        self.windows: dict[str, RemoteSession] = {}
        self.ordered: list[RemoteSession] = []
        self.counts: Counter[Target] = Counter()
        self.errors: dict[str, str] = {}
        targets = {self.project.endpoint} if self.project else ui.catalogue.remote_endpoints()
        self.known = bool(targets)
        self.pending: dict[Future[list[RemoteSession]], Target] = {}
        self.empty.set_ellipsize(Pango.EllipsizeMode.END)
        self.empty.set_max_width_chars(58)
        self.rows.set_activate_on_single_click(True)
        self.rows.set_header_func(self.group)
        self.redraw_id = 0
        self.window.connect("destroy", self.stop)
        self.notice = label("", "appDetail", 58)
        self.fields.add(self.notice)
        self.more = self.disclosure(False)
        self.fields.add(self.more)
        self.details.get_style_context().add_class("summary")
        self.preview = TextLines()
        self.title = clipped_label("", "taskTitle", 48)
        self.title.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self.preview.add(self.title)
        self.details.pack_start(self.preview, True, True, 0)
        # The overlay shows its entire tree after the first filter pass.
        self.details.show_all()
        for widget in (self.notice, self.more, self.details):
            widget.set_no_show_all(True)
        self.device: Device | None = None
        self.endpoint: Target | None = None
        self.action = "Recover"

        # An SSH request already in progress can outlive the picker. Never
        # retain the GTK tree until it times out, or touch it on a worker.
        owner = weakref.ref(self)

        def deliver(future: Future[list[RemoteSession]]) -> None:
            if picker := owner():
                picker.loaded(future)

        for target in sorted(targets, key=lambda t: (t.destination, t.port or 0)):
            future = ui.ssh.recovery.submit(
                sessions, target, ui.ssh.control_path(target), scan=self.scan
            )
            self.pending[future] = target
            future.add_done_callback(lambda f: GLib.idle_add(deliver, f) if not f.cancelled() else None)
        self.present()

    def stop(self, _: Gtk.Window) -> None:
        # GTK holds the bound header callback even after unparenting the list.
        self.rows.set_header_func(None)
        self.scan.cancel()
        if self.redraw_id:
            GLib.source_remove(self.redraw_id)
        for future in self.pending:
            future.cancel()
        self.pending.clear()

    def loaded(self, future: Future[list[RemoteSession]]) -> None:
        target = self.pending.pop(future, None)
        if self.closing or target is None:
            return
        try:
            windows = future.result()
            if windows:
                self.ui.ssh.resolve(target)
                # Several SSH aliases can point at the same host. Keep the
                # first route shown for each display so late replies never
                # move a selection to a different workspace.
                for window in windows:
                    self.windows.setdefault(window.session, window)
        except (OSError, ValueError) as error:
            reason = (
                error.summary if isinstance(error, RequestError) else "Could not check remote windows"
            )
            login = target.destination + (f":{target.port}" if target.port else "")
            self.errors[f"{login} · {reason}"] = f"{login} · {error}"
        # Merge replies arriving together before rebuilding GTK rows.
        self.refresh()

    def disclosure(self, expanded: bool) -> Gtk.Button:
        button = Gtk.Button()
        button.get_style_context().add_class("recoveryMore")
        row = box(spacing=8)
        row.add(glyphs.Icon(glyphs.COLLAPSE if expanded else glyphs.EXPAND))
        text = clipped_label("", "appDetail", 46, tooltip_target=button)
        row.pack_start(text, True, True, 0)
        shortcut = label("Alt+1" if expanded else "Alt+2", "combo")
        shortcut.set_no_show_all(True)
        row.add(shortcut)
        watch_modifiers(button, lambda modifiers: shortcut.set_visible(modifiers == ALT))
        button.add(row)
        button.connect("clicked", lambda _: self.expand(not expanded))
        if expanded:
            assert self.project
            text.set_text(f"Other projects on {self.project.host} · {self.other_count}")
        else:
            self.more_label = text
        button.show_all()
        return button

    def expand(self, expanded: bool) -> None:
        if self.project and self.expanded != expanded and (self.other_count or self.expanded):
            self.entry.grab_focus_without_selecting()
            self.expanded = expanded
            self.filter()

    def key(self, win: Gtk.Window, event: Gdk.EventKey) -> bool:
        if self.project and event.state & (SHORTCUTS | SHIFT) == ALT:
            if event.keyval in (Gdk.KEY_1, Gdk.KEY_2):
                self.expand(event.keyval == Gdk.KEY_2)
                return True
        return super().key(win, event)

    def group(self, row: Gtk.ListBoxRow, before: Gtk.ListBoxRow | None) -> None:
        """GTK headers share the scroll area but never become search results."""
        child = row.get_child()
        if not isinstance(child, SessionRow):
            return
        target = child.item.target
        prior = before.get_child() if before else None
        previous = prior.item.target if isinstance(prior, SessionRow) else None
        if self.project:
            first = target != self.project and previous in (None, self.project)
            row.set_header(self.disclosure(True) if first else None)
            return
        if previous and previous.endpoint == target.endpoint:
            row.set_header(None)
            return
        header = box(spacing=8, style="recoveryDevice")
        header.pack_start(Device(target, self.ui.ssh, live=False), True, True, 0)
        count = self.counts[target.endpoint]
        header.add(label(f"{count} window" if count == 1 else f"{count} windows", "savedTime"))
        header.show_all()
        row.set_header(header)

    def refresh(self) -> None:
        if not self.redraw_id and not self.closing:
            self.redraw_id = GLib.idle_add(self.sync)

    def sync(self) -> None:
        self.redraw_id = 0
        if self.closing:
            return
        self.ordered = sorted(self.windows.values(), key=order)
        self.destinations = self.workspaces(self.ui)
        # A local SSH alias may have resolved since the last reply.
        self.counts.clear()
        self.filter()

    def status(self, has_rows: bool, searching: bool) -> str:
        """Keep successful results usable when another device is slow or offline."""
        message = ""
        if self.pending:
            message = "Checking for running windows…"
        elif len(self.errors) == 1:
            message = next(iter(self.errors))
        elif self.errors:
            message = f"Could not check {len(self.errors)} devices"
        self.notice.set_visible(bool(message and has_rows))
        self.notice.set_text(message)
        detail = "\n".join(self.errors.values()) or None
        self.notice.set_tooltip_text(detail)
        self.empty.set_tooltip_text(detail)
        if message:
            return message
        if not self.known:
            return "No known SSH devices"
        if self.other_count:
            return "No matches in this project" if searching else "No windows to recover in this project"
        return "No matching windows" if searching else "No windows to recover"

    def filter(self, *_: object) -> None:
        keep = self.matches[self.index] if self.matches else None
        words = self.entry.get_text().casefold().split()
        matches, other = [], []
        for window in self.ordered:
            if window.session in self.ui.viewers:
                continue
            target = window.target
            if words:
                name = self.ui.ssh.name(target)
                task = self.destinations.get(target)
                title = task.title if task else target.folder
                text = f"{window.name} {window.session} {target.path} {name} {target.port or ''} {title}"
                haystack = text.casefold()
                if not all(word in haystack for word in words):
                    continue
            if self.project and target != self.project:
                other.append(window)
            else:
                matches.append(window)

        count = len(other)
        update_header = self.expanded and count != self.other_count
        self.other_count = count
        self.more.set_visible(bool(count) and not self.expanded)
        if self.expanded:
            matches.extend(other)
        elif count and self.project:
            unit = (
                ("match" if count == 1 else "matches")
                if words
                else ("window" if count == 1 else "windows")
            )
            extra = " more" if matches else ""
            self.more_label.set_text(f"Show {count}{extra} {unit} on {self.project.host}")

        if not self.project:
            counts = Counter(w.target.endpoint for w in matches)
            update_header = counts != self.counts
            self.counts = counts
        if update_header:
            self.rows.invalidate_headers()
        self.details.set_visible(bool(matches or self.project))
        empty = self.status(bool(matches), bool(words))
        self.limit = self.scroll.height_limit(self.window, self.body)
        self.replace(matches, empty, matches.index(keep) if keep in matches else 0)
        self.focus_order = (self.entry,)
        if self.more.get_visible():
            self.focus_order = (self.entry, self.more)
        elif count and self.expanded:
            first = self.rows.get_row_at_index(len(matches) - count)
            if first and (button := first.get_header()):
                self.focus_order = (self.entry, button)

    def content(self, item: RemoteSession) -> SessionRow:
        return SessionRow(item, show_path=item.target != self.project)

    @staticmethod
    def workspaces(ui: Shell) -> dict[Target, Task]:
        # Prefer the focused workspace, then the most recently visited match.
        destinations = {}
        for task in ui.recent + ui.catalogue.tasks:
            if task.id not in ui.closing and (target := task.remote):
                destinations.setdefault(target, task)
        return destinations

    def selected(self, listing: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
        super().selected(listing, row)
        child = row.get_child() if row else None
        target = child.item.target if isinstance(child, SessionRow) else self.project
        action = "Recover"
        if target:
            if target == self.project:
                self.title.set_text(target.path or "~")
            elif task := self.destinations.get(target):
                self.title.set_text(f"Recover in {task.title}")
            else:
                self.title.set_text(f"Create workspace “{target.folder}”")
                action = "Create & recover"
            if target.endpoint != self.endpoint:
                if self.device:
                    self.device.destroy()
                self.endpoint = target.endpoint
                self.device = Device(target, self.ui.ssh)
                self.preview.add(self.device)
                self.device.show()
        self.action = action
        self.update_hints()

    def search_hints(self) -> Rows:
        focus = self.window.get_focus()
        if focus == self.close:
            return super().search_hints()
        if isinstance(focus, Gtk.Button):
            return (("Enter", "Collapse" if self.expanded else "Expand"), ("Tab", "Move"))
        if self.matches:
            return (("↑↓", "Select"), ("Enter", self.action), ("Tab", "Move"))
        if self.more.get_visible():
            return (("Enter", "Show matches"), ("Tab", "Move"))
        return (("Tab", "Move"),)

    def accept(self) -> None:
        if self.closing:
            return
        if not self.matches:
            self.expand(True)
            return
        window = self.matches[self.index]
        self.dismiss(after=lambda: self.recover(window))

    def recover(self, window: RemoteSession) -> None:
        if window.session in self.ui.viewers:
            return
        task = self.workspaces(self.ui).get(window.target)
        if task is None:
            if any(t.remote == window.target for t in self.ui.catalogue.tasks):
                self.ui.notifications.error("Could not recover window", "The workspace is closing.")
                return
            # A surviving display can outlive the directory it was launched
            # from. Attaching only needs its ID, never a fresh project launch.
            projects = self.ui.catalogue.projects
            uri = next((p for p in projects if remote_project(p) == window.target), window.target.uri)
            task = Task.for_remote(uid(), uri)
            try:
                self.ui.catalogue.add_remote(task)
            except OSError as error:
                self.ui.notifications.error("Could not create workspace", str(error))
                return
        self.ui.open(task)
        if self.ui.current is task:
            self.ui.view_remote(task, window)
