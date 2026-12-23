"""Multiline Take Action overlay. Drafts stay editable during inference."""

from __future__ import annotations

import re
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import replace
from functools import partial
from html import escape
from pathlib import Path
from typing import TYPE_CHECKING

import cairo
from atowm_common.projects import DirectoryError
from atowm_viewer import Target

from atowm.codex.access import SignIn
from atowm.codex.client import SignedOut
from atowm.model import remote_project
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
    field_group,
    navigation_key,
    picker,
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
from atowm.workspaces.action_remote import RemotePreparation
from atowm.workspaces.action_server import SKILL, Skill, archive, skill_hints

if TYPE_CHECKING:
    from atowm.session.shell import Shell


class TakeAction(Overlay):
    def __init__(self, ui: Shell) -> None:
        super().__init__(ui, "Take Action", "atowm-action", ui.clear_prompt)
        assert ui.codex_access is not None
        self.access = ui.codex_access
        self.local = self.current = Path(ui.current.cwd)
        self.folder = self.current
        branch = ui.activity.worktrees.branch(ui.current.cwd)
        self.detail = f"Checkout on {branch}" if branch else "Current folder"
        self.home: tuple[Path, str] | None = None
        self.preparation = Preparation(ui.take_action)
        self.requested = False
        self.preparations = {"local": self.preparation}
        self.home_request: Future[tuple[Path, str]] | None = None
        self.projects = ui.catalogue.projects.copy()
        self.preview = Debounced(
            ui.pool, ui.autocomplete.debounceMs, self.analysis(), self.preview_ready
        )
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
        known = [ui.current.project, *self.projects]
        self.targets = {t.uri: t for uri in known if (t := remote_project(uri))}
        self.target = picker(
            [
                ("local", "This computer"),
                *((uri, self.target_label(t)) for uri, t in self.targets.items()),
                ("custom", "Add SSH target…"),
            ]
        )
        for cell in self.target.get_cells():
            cell.set_property("ellipsize", Pango.EllipsizeMode.MIDDLE)
            cell.set_property("max-width-chars", 20)
            cell.set_property("single-paragraph-mode", True)
        self.target.connect("notify::popup-shown", lambda *_: self.held.clear())
        fields.add(field_group("Target", self.target))
        self.custom = box(spacing=8)
        self.address = Gtk.Entry()
        self.address.set_placeholder_text("ssh://[user@]host[:port][/directory]")
        self.address.get_accessible().set_name("SSH address")
        self.address.connect("activate", self.connect_target)
        self.connect_button = button("Connect", self.connect_target)
        self.custom.pack_start(self.address, True, True, 0)
        self.custom.add(self.connect_button)
        fields.add(self.custom)
        self.custom.show_all()
        self.custom.hide()
        self.custom.set_no_show_all(True)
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
        self.start = button("Start", self.submit, style="primary")
        self.start.set_sensitive(False)
        actions.add(self.start)
        self.body.add(actions)
        self.focus_order = (self.target, self.address, self.connect_button, self.editor, self.start)
        self.window.connect("destroy", lambda *_: self.preview.cancel())
        self.window.connect_after("set-focus", lambda *_: self.update_hints())
        self.editor.connect(
            "notify::has-focus", lambda *_: set_class(pane, "current-field", self.editor.has_focus())
        )
        self.show(self.editor)
        if remote := ui.current.remote:
            self.target.set_active_id(remote.uri)
        self.target.connect("changed", self.select_target)
        self.select_target()
        detach = self.access.subscribe(self.access_changed)
        self.window.connect("destroy", lambda *_: detach())

    @staticmethod
    def target_label(target: Target) -> str:
        label = target.endpoint.uri.removeprefix("ssh://")
        return f"{label}  ·  {target.path}" if target.path else label

    def connect_target(self, *_: object) -> None:
        try:
            target = Target.parse(self.address.get_text().strip())
        except ValueError as error:
            super().notify_error("Cannot open SSH target", str(error))
            return
        if target.uri not in self.targets:
            self.targets[target.uri] = target
            self.target.insert(len(self.targets), target.uri, self.target_label(target))
        self.target.set_active_id(target.uri)
        self.editor.grab_focus()

    def select_target(self, *_: object) -> None:
        key = self.target.get_active_id()
        if not key:
            return
        self.preview.invalidate()
        self.home_request = None
        self.home = None
        self.plan = None
        self.skill_request = None
        self.skills.clear()
        self.picked.clear()
        if self.error_id:
            self.ui.notifications.remove(self.error_id)
            self.error_id = 0
        self.custom.set_visible(key == "custom")
        self.current = self.local
        target = self.targets.get(key)
        if target:
            self.current = Path(target.path or "~")
            if key not in self.preparations:
                self.preparations[key] = RemotePreparation(
                    target, self.projects, self.ui.ssh.control_path(target)
                )
        self.preparation = self.preparations.get(key, self.preparations["local"])
        self.target.set_tooltip_text(target.uri if target else None)
        self.folder, self.detail = self.current, "Current folder"
        self.show_location()
        self.changed()
        if key == "custom":
            self.address.grab_focus()
            return
        if isinstance(self.preparation, RemotePreparation):
            future = self.ui.pool.submit(self.preparation.home)
        else:
            future = self.ui.pool.submit(current_location, self.current)
        self.home_request = future
        self.update_hints()
        future.add_done_callback(lambda result: GLib.idle_add(self.home_ready, result))

    @property
    def pending(self) -> bool:
        return isinstance(self.preparation, RemotePreparation) and self.preparation.pending is not None

    @property
    def available(self) -> bool:
        return (
            isinstance(self.access.current, Ready)
            and not self.custom.get_visible()
            and (not isinstance(self.preparation, RemotePreparation) or self.home is not None)
            and not self.pending
        )

    def access_changed(self, reading: Reading[bool]) -> None:
        if self.busy or self.closing or self.pending:
            return
        self.target.set_sensitive(isinstance(reading, Ready))
        if isinstance(reading, SignIn):
            tip = f"{reading.message}\nRun {reading.command}"
        elif isinstance(reading, Failed):
            tip = f"{reading.message}\n{reading.detail}".strip()
        elif isinstance(reading, Ready):
            tip = "Start in a new workspace  ·  Enter"
        else:
            tip = "Checking Codex sign-in…"
        self.start.set_tooltip_text(tip)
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
            self.start.set_sensitive(self.available)
            self.show_location()
            self.suggest()
            return
        self.changed()

    def home_ready(self, result: Future[tuple[Path, str]]) -> None:
        if (
            result is not self.home_request
            or self.closing
            or self.busy
            or not self.window.get_realized()
        ):
            return
        self.home_request = None
        try:
            self.home = result.result()
        except (OSError, ValueError) as error:
            if isinstance(self.preparation, RemotePreparation):
                super().notify_error("Cannot open SSH target", str(error))
                self.update_hints()
            return
        if isinstance(self.preparation, RemotePreparation):
            self.current = self.home[0]
            self.folder, self.detail = self.home
            self.changed()
            return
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
        self.path.set_text(
            str(folder) if isinstance(self.preparation, RemotePreparation) else short_path(str(folder))
        )
        self.path.set_tooltip_text(str(folder))
        if self.custom.get_visible():
            self.path.set_text("")
            self.status.set_text("Enter an SSH address")
        if previous != folder:
            self.skill_request = None
            self.skills = {}
            self.suggest()

    def changed(self, *_: object) -> None:
        self.preview.compute = self.analysis()
        text = self.text()
        self.plan = None
        self.requested = False
        self.start.set_sensitive(self.available and bool(text.strip()))
        self.dismissed = False
        self.highlight(text)
        self.suggest()
        if not self.available and text.strip():
            # Keep the last verified destination visible while previews are paused.
            if not self.custom.get_visible():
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

    def analysis(self) -> Callable[[str], Plan]:
        # Bind the target and paths on GTK before the worker can race a switch.
        if isinstance(self.preparation, RemotePreparation):
            return partial(
                self.preparation.infer,
                current=self.current,
                autocomplete=self.ui.autocomplete,
                previous=self.folder,
            )
        return partial(
            infer,
            current=self.current,
            projects=self.projects,
            autocomplete=self.ui.autocomplete,
            previous=self.folder,
        )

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
        if not self.matches:
            self.suggest()
        # A changed destination always needs another explicit submission.
        if requested and previous == self.destination:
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
                    if isinstance(self.preparation, RemotePreparation):
                        self.skill_request = self.ui.pool.submit(
                            self.preparation.skills, self.destination[0]
                        )
                    else:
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
        if (
            result is not self.skill_request
            or self.busy
            or self.closing
            or not self.window.get_realized()
        ):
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
        if self.busy:
            return
        if self.pending:
            self.hints.set_hints(("F5", "Recheck"), ("Esc", "Close"))
            return
        failed = (
            isinstance(self.preparation, RemotePreparation) and not self.home and not self.home_request
        )
        recheck = (
            (("F5", "Recheck"),) if failed or isinstance(self.access.current, (SignIn, Failed)) else ()
        )
        if self.window.get_focus() != self.editor:
            self.hints.set_hints(("Enter", "Activate"), ("Tab", "Move"), *recheck)
        elif self.matches:
            self.hints.set_hints(("↑↓", "Select"), ("Enter/Tab", "Insert"), ("Esc", "Back"))
        else:
            actions = recheck
            if self.suffix:
                actions = (("Tab", "Complete"),)
            elif self.available and not self.requested:
                actions = (("Enter", "Start"),)
            self.hints.set_hints(
                *actions,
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
        if self.target.get_property("popup-shown"):
            return False
        if (
            (focus := win.get_focus())
            and (focus == self.target or focus.is_ancestor(self.target))
            and key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter)
            and not modifiers
        ):
            self.target.popup()
            return True
        if key == Gdk.KEY_F5 and not modifiers and not self.available:
            if self.repeated:
                return True
            if self.pending:
                self.submit()
            elif (
                isinstance(self.preparation, RemotePreparation)
                and not self.home
                and not self.home_request
            ):
                self.select_target()
            elif isinstance(self.access.current, (SignIn, Failed)):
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
        self.target.set_sensitive(not self.pending)
        self.editor.set_sensitive(not self.pending)
        if self.pending:
            self.start.set_sensitive(False)
            self.update_hints()
            super().notify_error(title, detail)
            return
        # A completed checkout is independent of later changes to its base.
        if not self.available or (self.plan and self.preparation.saved(self.plan)):
            self.access_changed(self.access.current)
        else:
            self.plan = None
            self.preview.schedule(self.text())
        self.update_hints()
        super().notify_error(title, detail)

    def submit(self, *_: object) -> None:
        text = self.text()
        if (not self.available and not self.pending) or self.requested or not text.strip():
            return
        plan = self.plan
        if not plan:
            self.requested = True
            self.start.set_sensitive(False)
            self.update_hints()
            self.preview.flush(text)
            return
        self.preview.cancel()

        picked = self.picked.copy()
        preparation = self.preparation

        def resolve() -> Prepared:
            try:
                return preparation.prepare(plan, picked)
            except DirectoryError as error:
                raise ValueError("The destination changed. Check the location and try again.") from error

        def archived(result: Future[None]) -> None:
            if error := result.exception():
                self.ui.notifications.error("Could not archive the unstarted Codex chat", str(error))

        def register(result: Prepared) -> None:
            task = result.task
            try:
                # Register the source repository. The workspace and History
                # still point at the exact checkout the chat was staged in.
                remote = task.remote
                project = replace(remote, path=str(plan.folder)).uri if remote else task.project
                self.ui.catalogue.add(task, project=project, remember=bool(remote))
            except OSError as error:
                # Catalogue.add rolled back. No terminal has been launched.
                if isinstance(preparation, RemotePreparation):
                    cleanup = self.ui.pool.submit(preparation.archive, task, result.session)
                else:
                    cleanup = self.ui.pool.submit(
                        archive, Path(task.cwd), result.session, self.ui.take_action
                    )
                cleanup.add_done_callback(lambda done: GLib.idle_add(archived, done))
                if not task.remote and task.project != task.cwd:
                    raise ValueError(f"Worktree saved at {short_path(task.cwd)}. {error}") from error
                raise

        def launch(result: Prepared) -> None:
            self.ui.sidebar()
            if result.task.remote:
                self.ui.history_changed()
            self.ui.spawn(result.task, result.argv, take_action=not result.task.remote)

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
