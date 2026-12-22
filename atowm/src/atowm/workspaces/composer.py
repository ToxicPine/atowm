"""Multiline Take Action overlay. Drafts stay editable during inference."""

from __future__ import annotations

import re
from concurrent.futures import Future
from html import escape
from pathlib import Path
from typing import TYPE_CHECKING

import cairo
from atowm_common.projects import DirectoryError

from atowm.model import Task
from atowm.projects import short_path
from atowm.theme import COLORS
from atowm.ui.bindings import Gdk, GLib, Gtk, Pango
from atowm.ui.debounce import Debounced
from atowm.ui.overlay import Overlay, Results, VerticalScroll
from atowm.ui.picker import PickerRows
from atowm.ui.widgets import (
    SHIFT,
    SHORTCUTS,
    KeyHints,
    TextLines,
    box,
    button,
    clipped_label,
    navigation_key,
    selection_index,
    set_class,
)
from atowm.workspaces.action import COMMANDS, TOKEN, DraftError, Plan, infer, prepare
from atowm.workspaces.action_server import skill_hints

if TYPE_CHECKING:
    from atowm.session.shell import Shell


class TakeAction(Overlay):
    def __init__(self, ui: Shell) -> None:
        super().__init__(ui, "Take Action", "atowm-action", ui.clear_prompt)
        self.current = Path(ui.current.cwd)
        self.folder = self.current
        self.detail = "Folder"
        self.requested = False
        self.projects = ui.catalogue.projects.copy()
        self.preview = Debounced(ui.pool, ui.autocomplete.debounceMs, self.analyze, self.preview_ready)
        self.plan: Plan | None = None
        self.skills: dict[str, str] | None = None
        self.matches: list[tuple[str, str]] = []
        self.index = 0
        self.page = 1
        self.suffix = ""
        self.dismissed = False

        fields = box(True, 12, "fields")
        self.editor = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False)
        self.editor.get_accessible().set_name("Request for Codex")
        self.editor.set_left_margin(12)
        self.editor.set_right_margin(12)
        self.editor.set_top_margin(10)
        self.editor.set_bottom_margin(10)
        self.editor.set_pixels_inside_wrap(2)
        self.editor.set_pixels_below_lines(2)
        self.buffer = self.editor.get_buffer()
        self.token = self.buffer.create_tag(
            "token", foreground=COLORS["textStrong"], weight=Pango.Weight.BOLD
        )
        self.editor.connect_after("draw", self.draw_hint)
        self.buffer.connect("changed", self.changed)
        self.buffer.connect("notify::cursor-position", self.suggest)
        pane = VerticalScroll()
        pane.get_style_context().add_class("composer")
        pane.add(self.editor)
        pane.set_size_request(-1, 94)
        fields.add(pane)
        self.scroll = Results(ui.catalogue)
        self.rows = PickerRows(self.scroll)
        self.rows.set_activate_on_single_click(True)
        self.rows.connect("row-activated", lambda _, row: self.insert(row.get_index()))
        fields.add(self.scroll)
        self.scroll.show_all()
        self.scroll.hide()
        self.scroll.set_no_show_all(True)
        self.body.add(fields)

        summary = TextLines("summary")
        self.status = clipped_label(self.detail, "status", 1)
        self.path = clipped_label("", "destination", 1)
        self.show_location()
        self.path.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        summary.add(self.status)
        summary.add(self.path)
        self.body.add(summary)
        actions = box(spacing=8, style="actions")
        self.hints = KeyHints(clip=True)
        actions.pack_start(self.hints, True, True, 0)
        self.start = button("Start", self.submit, "Start in a new workspace  ·  Enter", "primary")
        self.start.set_sensitive(False)
        actions.add(self.start)
        self.body.add(actions)
        self.focus_order = (self.editor, self.start)
        self.window.connect("destroy", lambda *_: self.preview.cancel())
        self.window.connect_after("set-focus", lambda *_: self.update_hints())
        self.editor.connect(
            "notify::has-focus", lambda *_: set_class(pane, "current-field", self.editor.has_focus())
        )
        self.show(self.editor)

    def text(self) -> str:
        return self.buffer.get_text(*self.buffer.get_bounds(), False)

    def cursor(self) -> int:
        return self.buffer.get_iter_at_mark(self.buffer.get_insert()).get_offset()

    def draw_hint(self, view: Gtk.TextView, cr: cairo.Context) -> None:
        # Draw outside the buffer. A suggestion cannot leak into copy, undo or submission.
        empty = not self.buffer.get_char_count()
        hint = "Describe a task for Codex…" if empty else self.suffix
        if not hint:
            return
        rect = view.get_iter_location(self.buffer.get_end_iter())
        x, y = view.buffer_to_window_coords(Gtk.TextWindowType.WIDGET, rect.x, rect.y)
        layout = view.create_pango_layout("")
        layout.set_markup(f'<span foreground="{COLORS["textHint"]}">{escape(hint)}</span>', -1)
        layout.set_width(max(1, view.get_allocated_width() - x - 12) * Pango.SCALE)
        layout.set_ellipsize(Pango.EllipsizeMode.END)
        Gtk.render_layout(view.get_style_context(), cr, x + 1, y, layout)

    def show_location(self) -> None:
        self.status.set_text(self.detail)
        self.path.set_text(short_path(str(self.folder)))

    def changed(self, *_: object) -> None:
        text = self.text()
        self.plan = None
        self.requested = False
        self.start.set_label("Start")
        self.start.set_sensitive(bool(text.strip()))
        self.dismissed = False
        self.buffer.remove_tag(self.token, *self.buffer.get_bounds())
        for match in re.finditer(r"(?<!\S)(?:\$[\w.-]*|/[a-z]*)(?=\s|$)", text):
            if match[0].startswith("$") or any(word.startswith(match[0]) for word in COMMANDS):
                self.buffer.apply_tag(
                    self.token,
                    self.buffer.get_iter_at_offset(match.start()),
                    self.buffer.get_iter_at_offset(match.end()),
                )
        self.suggest()
        if not text.strip() or (
            TOKEN.fullmatch(text.strip()) and (self.matches or text.strip() in ("/", "$"))
        ):
            self.preview.cancel()
            self.folder, self.detail = self.current, "Folder"
        else:
            self.preview.schedule(text)
        self.show_location()

    def analyze(self, text: str) -> Plan:
        return infer(text, self.current, self.projects, self.ui.autocomplete, self.folder)

    def preview_ready(self, result: Future[Plan]) -> None:
        if self.closing or self.busy or not self.window.get_realized():
            return
        requested, self.requested = self.requested, False
        self.start.set_label("Start")
        self.start.set_sensitive(True)
        try:
            plan = result.result()
        except (OSError, ValueError) as error:
            if isinstance(error, DraftError):
                self.status.set_text(str(error))
            elif isinstance(error, DirectoryError):
                super().notify_error("Cannot open project", "Choose an accessible folder.")
            elif requested or not self.error_id:
                super().notify_error("Could not check the location", str(error))
            self.update_hints()
            return
        changed = (self.folder, self.detail) != (plan.folder, plan.detail)
        self.plan = plan
        self.folder, self.detail = plan.folder, plan.detail
        self.show_location()
        # Enter may have arrived before the latest inference. Never start in
        # a different folder or checkout until the user has seen the change.
        if requested and changed:
            self.start.set_label("Confirm")
        if not self.matches:
            self.suggest()
        if requested and not changed:
            self.submit()

    def suggest(self, *_: object) -> None:
        text, cursor = self.text(), self.cursor()
        self.suffix = ""
        choices: dict[str, str] = {}
        if self.dismissed:
            self.update_hints()
            return
        if not self.buffer.get_has_selection() and (match := TOKEN.search(text[:cursor])):
            token = match[0]
            if token.startswith("$"):
                if self.skills is None:
                    self.skills = {}
                    future = self.ui.pool.submit(skill_hints, self.current)
                    future.add_done_callback(lambda result: GLib.idle_add(self.skills_ready, result))
                choices = self.skills
            elif all(word in COMMANDS for word in text[: match.start()].split()):
                choices = COMMANDS
            self.matches = [(k, v) for k, v in choices.items() if k.startswith(token) and k != token]
        else:
            self.matches = []
            if self.plan and cursor == len(text) and not self.buffer.get_has_selection():
                self.suffix = self.plan.suffix
        self.editor.queue_draw()
        self.index = 0
        if self.matches:
            self.rows.replace(self.matches, self.row)
            self.rows.show_all()
            self.scroll.show()
            self.fit()
            self.rows.select(0)
        else:
            self.scroll.hide()
        self.update_hints()

    def skills_ready(self, result: Future[dict[str, str]]) -> None:
        if self.closing or not self.window.get_realized():
            return
        try:
            self.skills = {"$" + k: " ".join(v.split()) for k, v in result.result().items()}
        except (OSError, ValueError) as error:
            self.skills = None
            super().notify_error("Could not load Codex skills", str(error))
            return
        self.suggest()

    def row(self, item: tuple[str, str]) -> Gtk.Widget:
        row = box(spacing=12)
        row.add(clipped_label(item[0], "taskTitle", 22))
        row.pack_start(clipped_label(item[1], "appDetail", 1), True, True, 0)
        return row

    def refit(self) -> None:
        super().refit()
        if self.matches:
            self.fit()

    def fit(self) -> None:
        self.page = self.rows.fit(min(190, self.scroll.height_limit(self.window, self.body)))

    def update_hints(self) -> None:
        if self.window.get_focus() != self.editor:
            self.hints.set_hints(("Enter", "Activate"), ("Tab", "Move"))
        elif self.matches:
            self.hints.set_hints(("↑↓", "Select"), ("Tab", "Insert"), ("Esc", "Back"))
        else:
            first = ("Tab", "Complete") if self.suffix else ("Enter", self.start.get_label() or "Start")
            self.hints.set_hints(
                first,
                ("Shift+Enter", "New line"),
                ("Esc", "Close"),
                shift=(("Shift+Enter", "New line"),),
            )

    def insert(self, index: int) -> None:
        match = TOKEN.search(self.text()[: self.cursor()])
        if match:
            suffix = self.matches[index][0][len(match[0]) :] + " "
            self.buffer.insert_at_cursor(suffix)
            self.editor.grab_focus()

    def key(self, win: Gtk.Window, event: Gdk.EventKey) -> bool:
        if win.get_focus() == self.editor and not event.state & (SHORTCUTS | SHIFT):
            key = navigation_key(event.keyval)
            if self.matches:
                if key == Gdk.KEY_Escape:
                    self.dismissed = True
                    self.matches = []
                    self.scroll.hide()
                    self.update_hints()
                    return True
                if key in (Gdk.KEY_Tab, Gdk.KEY_KP_Tab):
                    self.insert(self.index)
                    return True
                if key not in (Gdk.KEY_Home, Gdk.KEY_End):
                    index = selection_index(key, self.index, len(self.matches), self.page)
                    if index is not None:
                        self.index = index
                        self.rows.select(index)
                        return True
            if key in (Gdk.KEY_Tab, Gdk.KEY_KP_Tab) and self.suffix:
                self.buffer.insert_at_cursor(self.suffix)
                return True
            if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
                self.submit()
                return True
        return super().key(win, event)

    def notify_error(self, title: str, detail: str) -> None:
        # Recheck before retrying if a folder or branch disappeared after the preview.
        self.start.set_label("Start")
        self.plan = None
        self.preview.schedule(self.text())
        super().notify_error(title, detail)

    def submit(self, *_: object) -> None:
        text = self.text()
        if self.requested or not text.strip():
            return
        plan = self.plan
        if not plan:
            self.requested = True
            self.start.set_label("Checking…")
            self.start.set_sensitive(False)
            self.update_hints()
            self.preview.flush(text)
            return
        self.start.set_label("Starting…")

        def resolve() -> tuple[Task, list[str]]:
            try:
                return prepare(plan)
            except DirectoryError as error:
                raise ValueError("The destination changed. Check the location and try again.") from error

        def register(result: tuple[Task, list[str]]) -> None:
            task, _ = result
            try:
                self.ui.catalogue.add(task, register=True)
            except OSError as error:
                if task.project != task.cwd:
                    raise ValueError(f"Worktree saved at {short_path(task.cwd)}. {error}") from error
                raise

        def launch(result: tuple[Task, list[str]]) -> None:
            task, argv = result
            self.ui.sidebar()
            self.ui.spawn(task, argv)

        self.run_action(
            "Could not start Codex",
            resolve,
            register,
            launch,
        )
