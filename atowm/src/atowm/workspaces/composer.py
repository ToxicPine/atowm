"""Multiline Take Action overlay. Drafts stay editable during inference."""

from __future__ import annotations

import re
import shlex
from concurrent.futures import Future
from dataclasses import replace
from html import escape
from pathlib import Path
from typing import TYPE_CHECKING

import cairo
from atowm_common.projects import DirectoryError

from atowm.codex.access import SignIn
from atowm.codex.client import SignedOut, codex_executable
from atowm.projects import short_path
from atowm.reading import Failed, Reading, Ready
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
from atowm.workspaces.action import (
    COMMANDS,
    TOKEN,
    DraftError,
    Plan,
    Preparation,
    Prepared,
    command_choices,
    current_location,
    infer,
    parse,
)
from atowm.workspaces.action_server import SKILL, Skill, archive, skill_hints

if TYPE_CHECKING:
    from atowm.session.shell import Shell


class TakeAction(Overlay):
    def __init__(self, ui: Shell) -> None:
        super().__init__(ui, "Take Action", "atowm-action", ui.clear_prompt)
        assert ui.codex_access is not None
        self.access = ui.codex_access
        self.login = f"{codex_executable()} login"
        self.current = Path(ui.current.cwd)
        self.folder = self.current
        branch = ui.activity.worktrees.branch(ui.current.cwd)
        self.detail = f"Checkout on {branch}" if branch else "Current folder"
        self.home: tuple[Path, str] | None = None
        self.preparation = Preparation(ui.take_action)
        self.requested = False
        self.projects = ui.catalogue.projects.copy()
        self.preview = Debounced(ui.pool, ui.autocomplete.debounceMs, self.analyze, self.preview_ready)
        self.plan: Plan | None = None
        self.destination = self.folder, self.detail
        self.skill_request: Future[dict[str, Skill]] | None = None
        self.skills: dict[str, Skill] = {}
        self.picked: dict[str, Path] = {}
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
        detach = self.access.subscribe(self.access_changed)
        self.window.connect("destroy", lambda *_: detach())
        future = ui.pool.submit(current_location, self.current)
        future.add_done_callback(lambda result: GLib.idle_add(self.home_ready, result))

    @property
    def available(self) -> bool:
        return isinstance(self.access.current, Ready)

    def access_changed(self, reading: Reading[bool]) -> None:
        if self.busy or self.closing:
            return
        if isinstance(reading, Ready):
            if self.error_id:
                self.ui.notifications.remove(self.error_id)
                self.error_id = 0
        else:
            self.preview.invalidate()
            self.skill_request = None
            self.skills.clear()
            if self.requested:
                super().notify_error("Could not start Codex", reading.message)
        if self.plan and self.preparation.saved(self.plan):
            # Retry the checkout already created, even if the original base has moved.
            self.plan = replace(self.plan, suffix="")
            self.start.set_label("Retry")
            self.start.set_sensitive(self.available)
            self.show_location()
            self.suggest()
            return
        self.changed()

    def home_ready(self, result: Future[tuple[Path, str]]) -> None:
        if self.closing or self.busy or not self.window.get_realized():
            return
        try:
            self.home = result.result()
        except (OSError, ValueError):
            return  # The next preview checks the actual destination.
        if not self.plan and not self.requested and self.folder == self.current:
            self.folder, self.detail = self.home
            self.show_location()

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
        tree = self.preparation.saved(self.plan) if self.plan else None
        folder = tree.path / tree.subdir if tree else self.folder
        previous, _ = self.destination
        self.destination = folder, "Saved worktree" if tree else self.detail
        self.status.set_text(self.destination[1])
        self.path.set_text(short_path(str(folder)))
        if previous != folder:
            self.skill_request = None
            self.skills = {}
            self.suggest()

    def changed(self, *_: object) -> None:
        text = self.text()
        self.plan = None
        self.requested = False
        self.start.set_label("Start")
        self.start.set_sensitive(self.available and bool(text.strip()))
        self.dismissed = False
        self.highlight(text)
        self.suggest()
        if not self.available and text.strip():
            # Keep the last verified destination visible while previews are paused.
            self.status.set_text(self.destination[1])
            return
        if not text.strip() or (
            TOKEN.fullmatch(text.strip()) and (self.matches or text.strip() in ("/", "$"))
        ):
            self.preview.cancel()
            self.folder, self.detail = self.home or (self.current, "Current folder")
        elif self.home and (prompt := self.local_prompt(text)):
            self.preview.cancel()
            self.folder, self.detail = self.home
            self.plan = Plan(*self.home, None, prompt, "")
        else:
            self.preview.schedule(text)
        self.show_location()

    @staticmethod
    def local_prompt(text: str) -> str | None:
        if text.lstrip().startswith("/"):
            try:
                # Leave any filesystem checks to the preview worker.
                commands, prompt = parse(text, check_paths=False)
            except DraftError:
                return None
            if "/here" in commands:
                return prompt
        return None

    def highlight(self, text: str) -> None:
        self.buffer.remove_tag(self.token, *self.buffer.get_bounds())

        def bold(match: re.Match[str]) -> None:
            self.buffer.apply_tag(
                self.token,
                self.buffer.get_iter_at_offset(match.start()),
                self.buffer.get_iter_at_offset(match.end()),
            )

        names = set()
        for match in SKILL.finditer(text):
            names.add(match[1])
            bold(match)
        for name in self.picked.keys() - names:
            del self.picked[name]
        if partial := re.search(r"(?<![\w$])\$$", text):
            bold(partial)
        for match in re.finditer(r"\S+", text):
            if not any(word.startswith(match[0]) for word in COMMANDS):
                break
            bold(match)

    def analyze(self, text: str) -> Plan:
        return infer(text, self.current, self.projects, self.ui.autocomplete, self.folder)

    def preview_ready(self, result: Future[Plan]) -> None:
        if self.closing or self.busy or not self.window.get_realized():
            return
        if isinstance(error := result.exception(), SignedOut):
            self.access.signed_out(error, self.ui.autocomplete.codexHome)
            if self.available:
                # A login change overtook the preview. Don't replay Enter.
                if self.requested:
                    super().notify_error("Could not start Codex", "Codex sign-in changed. Try again.")
                self.changed()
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
        previous = self.destination
        self.plan = plan
        self.folder, self.detail = plan.folder, plan.detail
        self.show_location()
        changed = previous != self.destination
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
        if (
            self.available
            and not self.buffer.get_has_selection()
            and (match := TOKEN.search(text[:cursor]))
        ):
            token = match[0]
            if token.startswith("$"):
                if self.skill_request is None:
                    self.skill_request = self.ui.pool.submit(
                        skill_hints, self.destination[0], self.ui.take_action
                    )
                    self.skill_request.add_done_callback(
                        lambda result: GLib.idle_add(self.skills_ready, result)
                    )
                choices = {"$" + k: v.description for k, v in self.skills.items()}
            else:
                used = set(text[: match.start()].split())
                if used <= COMMANDS.keys():
                    choices = command_choices(used)
            prefix = token.casefold()
            matches = [
                (k, v) for k, v in choices.items() if k.casefold().startswith(prefix) and k != token
            ]
        else:
            matches = []
            if self.plan and cursor == len(text) and not self.buffer.get_has_selection():
                self.suffix = self.plan.suffix
        self.editor.queue_draw()
        if matches == self.matches:
            self.update_hints()
            return
        self.matches = matches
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

    def skills_ready(self, result: Future[dict[str, Skill]]) -> None:
        if result is not self.skill_request or self.closing or not self.window.get_realized():
            return
        try:
            self.skills = result.result()
        except SignedOut as error:
            self.access.signed_out(error, self.ui.take_action.codexHome)
            return
        except (OSError, ValueError) as error:
            self.skill_request = None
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
        reading = self.access.current
        if isinstance(reading, SignIn):
            prefix = f"CODEX_HOME={shlex.quote(reading.home)} " if reading.home else ""
            self.hints.set_hints(("F5", "Recheck"), ("", f"Run {prefix}{self.login}"))
        elif isinstance(reading, Failed):
            self.hints.set_hints(("F5", "Recheck"), ("", f"{reading.message} {reading.detail}".strip()))
        elif not isinstance(reading, Ready):
            self.hints.set_note("Checking Codex sign-in…")
        elif self.window.get_focus() != self.editor:
            self.hints.set_hints(("Enter", "Activate"), ("Tab", "Move"))
        elif self.matches:
            self.hints.set_hints(("↑↓", "Select"), ("Enter/Tab", "Insert"), ("Esc", "Back"))
        else:
            first = ("Tab", "Complete") if self.suffix else ("Enter", self.start.get_label() or "Start")
            self.hints.set_hints(
                first,
                ("Shift+Enter", "New line"),
                ("Esc", "Close"),
                shift=(("Shift+Enter", "New line"),),
            )

    def insert(self, index: int) -> None:
        text, end = self.text(), self.cursor()
        if match := TOKEN.search(text[:end]):
            name = self.matches[index][0]
            skill = self.skills.get(name[1:]) if name.startswith("$") else None
            if skill:
                if full := SKILL.match(text, match.start()):
                    end = max(end, full.end())
            else:
                while end < len(text) and text[end].isalpha():
                    end += 1
            self.buffer.begin_user_action()
            self.buffer.delete(
                self.buffer.get_iter_at_offset(match.start()), self.buffer.get_iter_at_offset(end)
            )
            self.buffer.insert_at_cursor(name + (" " if end == len(text) else ""))
            self.buffer.end_user_action()
            if skill:
                self.picked[name[1:]] = skill.path
            self.editor.grab_focus()

    def key(self, win: Gtk.Window, event: Gdk.EventKey) -> bool:
        key = navigation_key(event.keyval)
        modifiers = event.state & (SHORTCUTS | SHIFT)
        if key == Gdk.KEY_F5 and not modifiers and not self.available:
            if not self.repeated and isinstance(self.access.current, (SignIn, Failed)):
                self.access.recheck()
            return True
        if win.get_focus() == self.editor and not modifiers:
            if self.matches:
                if key == Gdk.KEY_Escape:
                    self.dismissed = True
                    self.matches = []
                    self.scroll.hide()
                    self.update_hints()
                    return True
                if key in (Gdk.KEY_Tab, Gdk.KEY_KP_Tab, Gdk.KEY_Return, Gdk.KEY_KP_Enter):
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
        # A completed checkout is independent of later changes to its base.
        if not self.available or (self.plan and self.preparation.saved(self.plan)):
            self.access_changed(self.access.current)
        else:
            self.start.set_label("Start")
            self.plan = None
            self.preview.schedule(self.text())
        self.update_hints()
        super().notify_error(title, detail)

    def submit(self, *_: object) -> None:
        text = self.text()
        if not self.available or self.requested or not text.strip():
            return
        plan = self.plan
        if not plan:
            self.requested = True
            self.start.set_label("Checking…")
            self.start.set_sensitive(False)
            self.update_hints()
            self.preview.flush(text)
            return
        self.preview.cancel()
        self.start.set_label("Starting…")

        picked = self.picked.copy()

        def resolve() -> Prepared:
            try:
                return self.preparation.prepare(plan, picked)
            except DirectoryError as error:
                raise ValueError("The destination changed. Check the location and try again.") from error

        def archived(result: Future[None]) -> None:
            if error := result.exception():
                self.ui.notifications.error("Could not archive the unstarted Codex chat", str(error))

        def register(result: Prepared) -> None:
            task = result.task
            try:
                self.ui.catalogue.add(task, register=True)
            except OSError as error:
                # Catalogue.add rolled back. No terminal has been launched.
                cleanup = self.ui.pool.submit(
                    archive, Path(task.cwd), result.session, self.ui.take_action
                )
                cleanup.add_done_callback(lambda done: GLib.idle_add(archived, done))
                if task.project != task.cwd:
                    raise ValueError(f"Worktree saved at {short_path(task.cwd)}. {error}") from error
                raise

        def launch(result: Prepared) -> None:
            self.ui.sidebar()
            self.ui.spawn(result.task, result.argv, take_action=True)

        def recover(error: Exception) -> None:
            if isinstance(error, SignedOut):
                self.access.signed_out(error, self.ui.take_action.codexHome)

        self.run_action(
            "Could not start Codex",
            resolve,
            register,
            launch,
            recover=recover,
            finish_detached=True,
        )
