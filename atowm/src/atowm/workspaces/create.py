"""Keyboard-first workspace creation, from project discovery to launch."""

from __future__ import annotations

from concurrent.futures import Future
from pathlib import Path
from typing import TYPE_CHECKING

from atowm_common import DEFAULT_TERMINAL
from atowm_viewer import Target
from atowm_viewer.project import check_project

from atowm.model import Task, uid
from atowm.projects import (
    MissingBase,
    Project,
    RemoteBranch,
    Worktree,
    WorktreeBase,
    WorktreeCreated,
    base_name,
    directory,
    short_path,
    worktree_path,
)
from atowm.ui import glyphs
from atowm.ui.bindings import Gdk, GLib, Gtk, Pango
from atowm.ui.motion import RESIZE, enabled
from atowm.ui.overlay import Overlay
from atowm.ui.widgets import (
    ALT,
    CTRL,
    SHIFT,
    SHORTCUTS,
    KeyHints,
    TextLines,
    box,
    button,
    field_group,
    label,
    navigation_key,
    optical_label,
    picker,
    set_class,
)
from atowm.workspaces.branches import BranchPicker
from atowm.workspaces.presets import Layout, local_command
from atowm.workspaces.selector import FolderBrowser, Selector

if TYPE_CHECKING:
    from atowm.session.shell import Shell


class Create(Overlay):
    def __init__(self, ui: Shell, preset: str = "") -> None:
        self.back = Gtk.Button()
        self.back.get_style_context().add_class("back")
        self.back.set_sensitive(False)
        self.back.connect("clicked", self.show_picker)
        super().__init__(ui, "Workspace", "atowm-create", ui.clear_form, title_button=self.back)
        ui.form = self
        self.local = {name: p["local"] for name, p in ui.presets.items() if p.get("local")}
        local = preset or ui.default_presets.get("local") or ""
        remote = preset or ui.default_presets.get("remote") or ""
        self.local_default = local if local in self.local else ""
        self.remote_default = remote if ui.presets.get(remote, {}).get("remote") else ""
        self.heading.set_max_width_chars(24)
        self.picking = True
        self.inspection: Future[Project] | None = None
        self.branches: BranchPicker | None = None
        self.base: WorktreeBase | None = None
        self.task_id = uid()
        self.saved: dict[str, Worktree] = {}
        self.project: Project | None = None
        self.pages = Gtk.Stack()
        self.pages.set_homogeneous(False)
        self.pages.set_transition_duration(RESIZE if enabled(ui.catalogue) else 0)
        self.pages.set_interpolate_size(True)
        self.folder = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_RIGHT)
        self.folder.set_transition_duration(self.pages.get_transition_duration())
        self.folder.set_valign(Gtk.Align.CENTER)
        self.path_label = optical_label("", "projectPath", 28)
        self.path_label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        path = box(spacing=8)
        path.add(optical_label("«", "chevron"))
        path.pack_start(self.path_label, True, True, 0)
        self.folder.add(path)
        self.caption.pack_start(self.folder, True, True, 0)
        self.body.add(self.pages)
        projects = ui.catalogue.projects.copy()
        if ui.current.project in projects:
            projects.remove(ui.current.project)
            projects.insert(0, ui.current.project)
        self.browser: FolderBrowser | None = None
        self.selector = Selector(
            ui.catalogue,
            projects,
            ui.ssh,
            self.choose,
            self.browse,
            self.update_picker,
        )
        self.search = self.selector.entry
        self.header.add(self.selector.position)
        self.pages.add_named(self.selector.page, "pick")
        self.details = details = box(True)
        self.pages.add_named(details, "details")
        self.fields = body = Gtk.Grid(
            orientation=Gtk.Orientation.VERTICAL, column_spacing=16, column_homogeneous=True
        )
        body.get_style_context().add_class("fields")
        self.controls = Gtk.Overlay()
        details.add(self.controls)
        fields = box(True)
        self.controls.add(fields)
        fields.add(body)

        self.title = Gtk.Entry()
        self.title.set_max_length(160)
        self.title.set_width_chars(8)
        self.name_field = field_group("Workspace name  ·  Optional", self.title)
        self.name_field.set_hexpand(True)
        body.attach(self.name_field, 0, 0, 2, 1)

        self.git = box(spacing=16)
        self.reveal = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN)
        self.reveal.set_transition_duration(self.pages.get_transition_duration())
        self.reveal.add(self.git)
        body.attach(self.reveal, 0, 1, 2, 1)
        self.mode = Gtk.ComboBoxText()
        self.choice = Gtk.ComboBoxText()
        self.choice_label = label("BRANCH", "field")
        self.git.pack_start(field_group("Checkout", self.mode), True, True, 0)
        self.choice_field = field_group(self.choice_label, self.choice)
        self.git.pack_start(self.choice_field, True, True, 0)
        self.base_button = Gtk.Button()
        self.base_button.get_style_context().add_class("branchChoice")
        self.base_button.connect("clicked", self.show_branches)
        branch = box(spacing=8)
        self.base_label = label("", limit=20)
        self.base_label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        branch.pack_start(self.base_label, True, True, 0)
        self.base_kind = label("", "path")
        branch.add(self.base_kind)
        branch.add(glyphs.Icon(glyphs.DOWN, 12))
        self.base_button.add(branch)
        self.base_field = field_group("Base branch", self.base_button)
        self.git.pack_start(self.base_field, True, True, 0)
        self.git.set_homogeneous(True)

        empty = "None (empty)" if "None" in self.local else "None"
        self.initial_app = picker((name, name or empty) for name in ("", *self.local))
        self.initial_app.set_active_id(self.local_default)
        self.combos = (self.mode, self.choice, self.initial_app)
        for combo in self.combos:
            for cell in combo.get_cells():
                cell.set_property("single-paragraph-mode", True)
                cell.set_property("ellipsize", Pango.EllipsizeMode.MIDDLE)
                cell.set_property("max-width-chars", 20)
        if self.local:
            self.initial_app.get_accessible().set_name("Preset")
            body.add(field_group("Preset", self.initial_app))

        self.summary = summary = TextLines("summary")
        self.status = label("", "status", 44)
        self.detail = label("", "destination", 58)
        self.detail.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        summary.add(self.status)
        summary.add(self.detail)
        fields.add(summary)
        actions = box(spacing=8, style="actions")
        self.hint = KeyHints(clip=True)
        actions.pack_start(self.hint, True, True, 0)
        self.submit = button("Create", self.create, "Ctrl+Enter from any field", "primary")
        actions.add(self.submit)
        details.add(actions)
        self.mode.connect("changed", self.choices)
        self.choice.connect("changed", self.preview)
        self.initial_app.connect("changed", self.preview)
        for combo in self.combos:
            # The popup receives the release of the key that opened it.
            combo.connect("notify::popup-shown", lambda *_: self.held.clear())
        self.pick_order: list[Gtk.Widget] = [
            self.selector.entry,
            self.selector.browse_button,
            self.selector.go,
        ]
        self.detail_order: list[Gtk.Widget] = [
            self.title,
            self.mode,
            self.choice,
            *([self.initial_app] if self.local else []),
            self.submit,
        ]
        self.fit_details()
        self.window.connect("set-focus", self.focus_changed)
        self.outer.show_all()
        self.selector.present(self.window, self.body)
        self.show(self.selector.entry)

    def fit_details(self) -> None:
        height = output.height if (output := self.output) else 720
        short = height < 504
        set_class(self.details, "short", short)
        self.fields.set_row_spacing(12 if short else 16)
        if app_field := self.initial_app.get_parent():
            # The stacked form needs 450px plus two 10px margins. Move
            # cells in place so a focused combo stays focused.
            side_by_side = height < 470
            span = 1 if side_by_side else 2
            self.fields.child_set_property(self.name_field, "width", span)
            self.fields.child_set_property(app_field, "width", span)
            self.fields.child_set_property(app_field, "left-attach", 1 if side_by_side else 0)
            self.fields.child_set_property(app_field, "top-attach", 0 if side_by_side else 2)
            self.detail_order.remove(self.initial_app)
            self.detail_order.insert(1 if side_by_side else 3, self.initial_app)

    def refit(self) -> None:
        super().refit()
        self.fit_details()
        self.selector.refit(self.window)
        if picker := self.editing:
            picker.refit()
        if self.browser:
            self.browser.refit(self.window)

    def browse(self, _: Gtk.Button) -> None:
        if self.browser is None:
            self.browser = FolderBrowser(self.window, self.choose, self.show_picker)
            self.pages.add_named(self.browser, "browse")
            self.browser.show_all()
        self.selector.position.hide()
        self.heading.set_text("BROWSE FOLDERS")
        self.close.set_tooltip_text("Close")
        self.pages.set_visible_child_full("browse", Gtk.StackTransitionType.SLIDE_LEFT)
        self.browser.chooser.grab_focus()

    def workspace_heading(self, preset: str = "") -> None:
        self.heading.set_ellipsize(Pango.EllipsizeMode.END if preset else Pango.EllipsizeMode.NONE)
        self.heading.set_hexpand(bool(preset))
        self.heading.set_text(f"WORKSPACE  ·  {preset}" if preset else "WORKSPACE")

    def update_picker(self, path: str | None) -> None:
        remote = path is not None and path.startswith("ssh://")
        preset = self.remote_default if remote else self.local_default
        self.workspace_heading(preset)
        self.selector.update_actions(opens=path is None or remote, preset=bool(preset))
        self.selector.update_hints(self.window.get_focus())

    @property
    def editing(self) -> BranchPicker | None:
        return self.branches if self.branches and self.branches.menu.get_visible() else None

    def show_branches(self, *_: object) -> None:
        if self.busy or self.closing or not self.project or self.editing:
            return
        if not self.branches:
            self.branches = BranchPicker(self, self.project)
        self.search = self.branches.entry
        set_class(self.controls, "choosingBranch", True)
        self.submit.set_label("Select")
        self.submit.set_tooltip_text("Ctrl+Enter to create from the selected branch")
        self.back.set_tooltip_text("Cancel branch selection  ·  Esc")
        self.branches.open(self.base)

    def show_details(self, base: WorktreeBase | None = None, *, focus: bool = True) -> None:
        if not self.project or not (picker := self.editing):
            return
        picker.close()
        self.search = None
        set_class(self.controls, "choosingBranch", False)
        self.submit.set_label("Create")
        self.submit.set_tooltip_text("Ctrl+Enter from any field")
        self.back.set_tooltip_text(f"Change project  ·  Esc\n{self.project.path}")
        if base is not None:
            self.base = base
        self.preview()
        if focus:
            self.base_button.grab_focus()

    def outside(self, win: Gtk.Window, event: Gdk.EventButton) -> bool:
        if self.editing and event.window == win.get_window():
            self.show_details()
            return True
        return super().outside(win, event)

    def show_picker(self, *_: object) -> None:
        if self.busy or self.closing:
            return
        if self.editing:
            self.show_details()
            return
        self.inspection = None
        self.project = None
        if self.branches:
            self.branches.destroy()
            self.branches = None
        self.base = None
        self.picking = True
        self.search = self.selector.entry
        self.folder.set_reveal_child(False)
        self.update_picker(self.selector.selected_path())
        self.initial_app.set_active_id(self.local_default)
        self.selector.position.show()
        self.back.set_sensitive(False)
        self.back.set_tooltip_text(None)
        self.close.set_tooltip_text("Close  ·  Esc")
        self.pages.set_visible_child_full("pick", Gtk.StackTransitionType.SLIDE_RIGHT)
        self.selector.entry.grab_focus()
        self.selector.entry.select_region(0, -1)

    def choose(self, path: str | None, *, empty: bool = False) -> None:
        if self.busy or self.closing or not self.picking:
            return
        if path is None:
            self.dismiss(after=lambda: self.ui.home("" if empty else self.local_default))
            return
        if path.startswith("ssh://"):
            self.create_remote(path, "" if empty else self.remote_default)
            return
        if empty:
            self.initial_app.set_active(0)
            self.launch(Path(path))
            return
        self.workspace_heading()
        self.picking = False
        self.search = None
        self.path_label.set_text(short_path(path))
        self.folder.set_reveal_child(True)
        self.selector.position.hide()
        self.back.set_sensitive(True)
        self.back.set_tooltip_text(f"Change project  ·  Esc\n{path}")
        self.close.set_tooltip_text("Close")
        self.project = None
        self.submit.set_sensitive(False)
        self.git.set_sensitive(False)
        self.reveal.set_reveal_child(False)
        self.report("Checking project…", path)
        self.pages.set_visible_child_full("details", Gtk.StackTransitionType.SLIDE_LEFT)
        self.title.grab_focus()
        self.inspection = self.ui.pool.submit(Project.inspect, path)
        self.inspection.add_done_callback(lambda f: GLib.idle_add(self.refresh, f))

    def focus_changed(self, _: Gtk.Window, focus: Gtk.Widget | None) -> None:
        controls = self.pick_order + self.detail_order + [self.base_button]
        if self.branches:
            controls.extend((self.branches.entry, self.branches.remote))
        if (
            self.editing
            and focus
            and any(
                focus is widget or focus.is_ancestor(widget)
                for widget in (self.title, self.mode, self.initial_app)
            )
        ):
            self.show_details(focus=False)
        for control in controls:
            current = focus is not None and (focus is control or focus.is_ancestor(control))
            set_class(control, "current-field", current)
        self.update_hints(focus)

    def update_hints(self, focus: Gtk.Widget | None) -> None:
        if self.picking:
            self.selector.update_hints(focus)
            return
        if picker := self.editing:
            picker.update_hints(focus)
            return
        ctrl = (("Ctrl+Enter", "Create"),) if self.submit.get_sensitive() else ()
        hints = [("Enter", "Create"), ("Tab", "Move"), ("Esc", "Back")]
        if focus is self.base_button:
            self.hint.set_hints(
                ("↑↓", "Browse"),
                ("Enter", "Filter"),
                *hints[1:],
                ctrl=ctrl,
                alt=(("Alt+↓", "Open list"),),
            )
            return
        if focus is self.back:
            hints[0] = ("Enter", "Back")
        elif focus is self.close:
            hints[0] = ("Enter", "Close")
        elif not ctrl:
            hints.pop(0)
        if focus and focus.get_ancestor(Gtk.ComboBox):
            hints.insert(0, ("↑↓", "Select"))
        self.hint.set_hints(*hints, ctrl=ctrl)

    def tab_order(self) -> list[Gtk.Widget]:
        if self.picking:
            return self.pick_order
        order = [*self.detail_order, self.back]
        if self.mode.get_active_id() == "new":
            order[order.index(self.choice)] = self.base_button
        return order

    def cycle_focus(self, backward: bool) -> None:
        if picker := self.editing:
            focus = self.window.get_focus()
            if (
                focus is picker.entry
                and not backward
                and picker.remote.get_mapped()
                and picker.remote.is_sensitive()
            ):
                picker.remote.grab_focus()
                return
            if backward and focus and focus.is_ancestor(picker.remote):
                picker.entry.grab_focus_without_selecting()
                return
            # Resume traversal at the field that opened the dropdown.
            self.show_details()
        super().cycle_focus(backward)

    def key(self, win: Gtk.Window, event: Gdk.EventKey) -> bool:
        key = event.keyval
        if self.pages.get_visible_child_name() == "browse":
            if key == Gdk.KEY_Escape:
                self.show_picker()
                return True
            # Native buttons consume the release of the key that activates them.
            self.held.clear()
            return False  # Let GTK navigate folders and handle location entry.
        focus = win.get_focus()
        enter = key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter)
        modifiers = event.state & (SHORTCUTS | SHIFT)
        direction = navigation_key(key)
        if focus is self.base_button:
            if modifiers == ALT and direction == Gdk.KEY_Down:
                self.show_branches()
                return True
            if not modifiers and (
                direction
                in (
                    Gdk.KEY_Up,
                    Gdk.KEY_Down,
                    Gdk.KEY_Page_Up,
                    Gdk.KEY_Page_Down,
                    Gdk.KEY_Home,
                    Gdk.KEY_End,
                )
                or (key == Gdk.KEY_F5 and self.project and self.project.remotes)
            ):
                self.show_branches()
            elif (
                not modifiers & SHORTCUTS
                and key not in (Gdk.KEY_space, Gdk.KEY_KP_Space)
                and chr(Gdk.keyval_to_unicode(key)).isprintable()
            ):
                # Change focus before GTK dispatches this first character.
                self.show_branches()
                return False
        if picker := self.editing:
            if picker.remote.get_property("popup-shown"):
                return False
            return picker.key(event, win.get_focus()) or super().key(win, event)
        if any(c.get_property("popup-shown") for c in self.combos):
            return False
        if key == Gdk.KEY_Escape:
            if self.picking:
                self.dismiss()
            else:
                self.show_picker()
            return True
        if enter and modifiers == CTRL:
            self.create()
            return True
        if modifiers & SHORTCUTS:
            return super().key(win, event)
        if self.picking and self.selector.move(key, focus):
            return True
        if self.picking and enter and modifiers == SHIFT:
            self.choose(self.selector.selected_path(), empty=True)
            return True
        if focus in (
            self.selector.browse_button,
            self.selector.go,
            self.submit,
            self.base_button,
            self.back,
            self.close,
        ):
            return super().key(win, event)
        if enter:
            if self.picking:
                self.selector.accept()
            else:
                self.create()
            return True
        if focus and direction in (Gdk.KEY_Up, Gdk.KEY_Down):
            for combo in self.combos:
                if focus is combo or focus.is_ancestor(combo):
                    model = combo.get_model()
                    if model and len(model):
                        step = 1 if direction == Gdk.KEY_Down else -1
                        combo.set_active((combo.get_active() + step) % len(model))
                    return True
        return super().key(win, event)

    def report(self, message: str, detail: str) -> None:
        detail = " ".join(detail.splitlines())
        for line, value in ((self.status, message), (self.detail, detail)):
            line.set_text(value)
            line.set_tooltip_text(value)

    def refresh(self, future: Future[Project]) -> None:
        if self.closing or future is not self.inspection:
            return
        self.inspection = None
        # Enter during discovery commits the defaults. Never flash the Git
        # controls or replace the summary after accepting that submission.
        submitted, self.busy = self.busy, False
        try:
            project = future.result()
        except (ValueError, OSError, RuntimeError) as exc:
            self.body.set_sensitive(True)
            self.show_picker()
            self.notify_error("Cannot open project", str(exc))
            return
        if submitted:
            self.body.set_sensitive(True)
            self.launch(project.path, title=self.title.get_text().strip())
            return
        self.mode.remove_all()
        self.mode.append("current", "Current checkout")
        if project.worktrees:
            self.mode.append("existing", "Existing worktree")
        if project.branches or project.remotes:
            self.mode.append("new", "New worktree")
        self.project = project
        self.base = project.branches[0] if project.branches else next(iter(project.tracking), None)
        self.mode.set_active(0)
        show_git = bool(project.worktrees or project.branches or project.branch or project.remotes)
        self.git.set_sensitive(show_git)
        self.reveal.set_reveal_child(show_git)
        self.submit.set_sensitive(True)
        self.preview()

    def choices(self, *_: object) -> None:
        mode = self.mode.get_active_id()
        project = self.project
        if not mode or not project:
            return
        if self.editing:
            self.show_details(focus=False)
        self.choice.remove_all()
        self.choice_field.set_visible(mode != "new")
        self.base_field.set_visible(mode == "new")
        self.choice_label.set_text("WORKTREE" if mode == "existing" else "BRANCH")
        self.choice.set_sensitive(mode != "current")
        set_class(self.choice, "fixed", mode == "current")
        if mode == "current":
            self.choice.append("current", project.branch or "Detached HEAD")
        elif mode == "existing":
            for path in project.worktrees:
                self.choice.append(path, path)
        else:
            self.preview()
            return
        self.choice.set_active(0)

    @property
    def preset_name(self) -> str:
        return self.initial_app.get_active_id() or ""

    def preview(self, *_: object) -> None:
        if not self.project or self.busy:
            return
        mode, choice = self.mode.get_active_id(), self.choice.get_active_id()
        if not mode or (mode != "new" and not choice):
            return
        if not self.editing:
            self.submit.set_sensitive(mode != "new" or self.base is not None)
            self.update_hints(self.window.get_focus())
        self.choice.set_tooltip_text(choice)
        target = self.project.path
        name = self.preset_name
        self.initial_app.set_tooltip_text(self.initial_app.get_active_text())
        self.title.set_placeholder_text(self.ui.catalogue.default_title(str(target), name))
        message = f"Open {name}" if name else "Create empty workspace"
        if mode == "existing" and choice:
            target = Path(choice)
        elif mode == "new":
            target = worktree_path(self.task_id)
            name = base_name(self.base) if self.base else "Choose…"
            remote = isinstance(self.base, RemoteBranch)
            self.base_label.set_text(name)
            self.base_label.set_tooltip_text(name)
            self.base_kind.set_text(("Remote" if remote else "Local") if self.base else "")
            self.base_button.set_tooltip_text(f"Fetch latest {name} on Create" if remote else name)
            if self.base:
                source = f"latest {name}" if remote else f"local {name}"
                message = f"Create branch atowm/{self.task_id} from {source}"
            else:
                message = "Choose a base branch"
        self.report(message, str(target))

    def create(self, *_: object) -> None:
        if self.busy or self.closing:
            return
        if picker := self.editing:
            picker.accept()
            return
        if self.picking:
            path = self.selector.selected_path()
            if path is None or path.startswith("ssh://"):
                self.choose(path)
            else:
                self.launch(Path(path))
            return
        if self.inspection:
            self.freeze()
            return
        if not self.project:
            return
        mode, choice = self.mode.get_active_id(), self.choice.get_active_id()
        if not mode or not self.submit.is_sensitive():
            return
        self.launch(
            self.project.path,
            mode=mode,
            choice=self.base if mode == "new" else choice,
            title=self.title.get_text().strip(),
        )

    def create_remote(self, uri: str, preset: str) -> None:
        try:
            target = Target.parse(uri)
        except ValueError as error:
            self.notify_error("Could not create remote workspace", str(error))
            return

        catalogue = self.ui.catalogue
        control = self.ui.ssh.control_path(target)

        def prepare() -> Task:
            check_project(target, control)
            return Task.for_remote(self.task_id, uri)

        def start(task: Task) -> None:
            entries = self.ui.presets.get(preset, {}).get("remote", [])
            Layout(self.ui, task, entries).start()

        self.run_action("Cannot open project", prepare, catalogue.add_remote, start)

    def missing_base(self, error: MissingBase) -> None:
        project = self.project
        assert project
        if isinstance(error.base, str):
            project.branches.remove(error.base)
        else:
            project.tracking.pop(error.base, None)
            if self.branches:
                heads = self.branches.heads.get(error.base.remote, [])
                if error.base in heads:
                    heads.remove(error.base)
        self.base = None
        self.preview()
        self.base_button.grab_focus()

    def recover(self, error: Exception) -> None:
        if not self.project:
            if not self.picking:
                self.show_picker()
        elif isinstance(error, MissingBase):
            self.missing_base(error)
        elif isinstance(error, WorktreeCreated):
            # A retry opens the checkout we already made. A later explicit
            # choice of New worktree must get its own name and destination.
            path = str(error.tree.path)
            self.saved[path] = error.tree
            self.task_id = uid()
            if not self.project.worktrees:
                self.mode.insert(1, "existing", "Existing worktree")
            self.project.worktrees.append(path)
            self.mode.set_active_id("existing")
            self.choice.set_active_id(path)
            self.choice.grab_focus()

    def launch(
        self,
        path: Path,
        *,
        mode: str = "current",
        choice: WorktreeBase | None = None,
        title: str = "",
    ) -> None:
        catalogue, task_id = self.ui.catalogue, self.task_id
        name = self.preset_name
        entries = self.local.get(name, [])
        try:
            argv = local_command(self.ui, entries[0]) if entries else [DEFAULT_TERMINAL]
        except (OSError, ValueError) as error:
            self.recover(error)
            self.notify_error("Could not launch application", str(error))
            return

        tree = self.saved.get(choice) if mode == "existing" and isinstance(choice, str) else None

        def prepare() -> Task:
            nonlocal tree
            if mode == "new" and choice:
                tree = Project.inspect(path).create_worktree(choice, task_id)
                cwd = tree.path
            elif tree:
                cwd = tree.cwd()
            elif mode == "current":
                cwd = directory(path)
            else:
                cwd = Project.inspect(path).checkout(mode, choice, task_id)
            root = str(cwd if mode == "current" else path)
            return Task(tree.task_id if tree else task_id, title, root, str(cwd), argv)

        def register(task: Task) -> None:
            if not task.title:
                task.title = catalogue.default_title(task.project, name)
            try:
                catalogue.add(task, register=True)
            except OSError as error:
                if mode != "new" or not tree:
                    raise
                raise WorktreeCreated(tree, f"Use Existing worktree to reopen it. {error}") from error

        def start(task: Task) -> None:
            Layout(self.ui, task, entries).start()

        self.run_action(
            "Could not create workspace",
            prepare,
            register,
            start,
            recover=self.recover,
            finish_detached=mode == "new",
        )
