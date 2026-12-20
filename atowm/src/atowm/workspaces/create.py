"""Keyboard-first workspace creation, from project discovery to launch."""

from __future__ import annotations

from concurrent.futures import Future
from pathlib import Path
from typing import TYPE_CHECKING

from atowm.model import Task, uid
from atowm.projects import Project, directory, worktree_path
from atowm.ui.bindings import Gdk, GLib, Gtk, Pango
from atowm.ui.motion import RESIZE, enabled
from atowm.ui.overlay import Overlay
from atowm.ui.widgets import KeyHints, box, button, label, optical_label, picker, set_class
from atowm.workspaces.selector import FolderBrowser, Selector, short_path

if TYPE_CHECKING:
    from atowm.session.shell import Shell


class Create(Overlay):
    def __init__(self, ui: Shell) -> None:
        self.back = Gtk.Button()
        self.back.get_style_context().add_class("back")
        self.back.set_can_focus(False)
        self.back.set_sensitive(False)
        self.back.connect("clicked", self.show_picker)
        super().__init__(ui, "Workspace", "atowm-create", 528, ui.clear_form, title_button=self.back)
        ui.form = self
        self.picking = True
        self.revision = 0
        self.pending_submit = False
        self.inspecting = False
        self.task_id = uid()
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
        if ui.current and ui.current.project in projects:
            projects.remove(ui.current.project)
            projects.insert(0, ui.current.project)
        self.browser: FolderBrowser | None = None
        self.selector = Selector(ui.catalogue, projects, self.choose, self.browse)
        self.header.add(self.selector.position)
        self.pages.add_named(self.selector.page, "pick")
        details = box(True)
        self.pages.add_named(details, "details")
        body = self.fields = box(True, 12, "fields")
        details.add(body)

        def field(title: str, widget: Gtk.Widget) -> None:
            group = box(True, 5)
            caption = label(title.upper(), "field")
            caption.set_mnemonic_widget(widget)
            group.add(caption)
            group.add(widget)
            body.add(group)

        self.title = Gtk.Entry()
        self.title.set_max_length(160)
        field("Workspace name  ·  Optional", self.title)

        self.git = box(spacing=12)
        self.reveal = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN)
        self.reveal.set_transition_duration(self.pages.get_transition_duration())
        self.reveal.add(self.git)
        body.add(self.reveal)
        self.mode = Gtk.ComboBoxText()
        self.choice = Gtk.ComboBoxText()
        self.choice_label = label("BRANCH", "field")
        for caption, combo in (
            (label("CHECKOUT", "field"), self.mode),
            (self.choice_label, self.choice),
        ):
            column = box(True, 5)
            caption.set_mnemonic_widget(combo)
            column.add(caption)
            column.add(combo)
            self.git.pack_start(column, True, True, 0)
        self.git.set_homogeneous(True)

        self.initial_app = picker((k, k) for k in ui.controllers)
        for combo, limit in ((self.choice, 20), (self.initial_app, 40)):
            for cell in combo.get_cells():
                cell.set_property("single-paragraph-mode", True)
                cell.set_property("ellipsize", Pango.EllipsizeMode.MIDDLE)
                cell.set_property("max-width-chars", limit)
        if len(ui.controllers) > 1:
            self.initial_app.get_accessible().set_name("Open with")
            field("Open with", self.initial_app)

        summary = box(True, 4, "summary")
        self.status = label("", "status", 54)
        self.detail = label("", "destination", 58)
        self.detail.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        summary.add(self.status)
        summary.add(self.detail)
        details.add(summary)
        actions = box(spacing=10, style="actions")
        actions.pack_start(KeyHints(("Tab", "Move"), ("↑↓", "Select")), True, True, 0)
        self.submit = button("Create", self.create, "Ctrl+Enter from any field", "primary")
        actions.add(self.submit)
        details.add(actions)
        self.mode.connect("changed", self.choices)
        self.choice.connect("changed", self.preview)
        self.initial_app.connect("changed", self.preview)
        self.pick_order: list[Gtk.Widget] = [
            self.selector.entry,
            self.selector.browse_button,
            self.selector.go,
        ]
        self.detail_order: list[Gtk.Widget] = [
            self.title,
            self.mode,
            self.choice,
            *([self.initial_app] if len(ui.controllers) > 1 else []),
            self.submit,
        ]
        self.window.connect("set-focus", self.focus_changed)
        self.outer.show_all()
        self.selector.present(self.window, self.body)
        self.show(self.selector.entry)

    def browse(self, _: Gtk.Button) -> None:
        if self.browser is None:
            self.browser = FolderBrowser(self.window, self.choose, self.show_picker)
            self.pages.add_named(self.browser, "browse")
            self.browser.show_all()
        self.selector.position.hide()
        self.heading.set_text("BROWSE FOLDERS")
        self.close.set_tooltip_text("Close workspace dialog")
        self.pages.set_visible_child_full("browse", Gtk.StackTransitionType.SLIDE_LEFT)
        self.browser.chooser.grab_focus()

    def show_picker(self, *_: object) -> None:
        if self.busy or self.closing:
            return
        self.revision += 1
        self.pending_submit = False
        self.inspecting = False
        self.project = None
        self.picking = True
        self.folder.set_reveal_child(False)
        self.heading.set_text("WORKSPACE")
        self.selector.position.show()
        self.back.set_sensitive(False)
        self.back.set_tooltip_text(None)
        self.close.set_tooltip_text("Close  ·  Esc")
        self.pages.set_visible_child_full("pick", Gtk.StackTransitionType.SLIDE_RIGHT)
        self.selector.entry.grab_focus()
        self.selector.entry.select_region(0, -1)

    def choose(self, path: str | None) -> None:
        if self.busy or self.closing or not self.picking:
            return
        if path is None:
            self.dismiss(after=self.ui.home)
            return
        self.heading.set_text("WORKSPACE")
        self.picking = False
        self.path_label.set_text(short_path(path))
        self.folder.set_reveal_child(True)
        self.selector.position.hide()
        self.back.set_sensitive(True)
        self.back.set_tooltip_text(f"Change project  ·  Esc\n{path}")
        self.close.set_tooltip_text("Close workspace dialog")
        self.revision += 1
        self.pending_submit = False
        self.project = None
        self.inspecting = True
        self.submit.set_sensitive(False)
        self.git.set_sensitive(False)
        self.reveal.set_reveal_child(False)
        self.report("Checking project…", path)
        self.pages.set_visible_child_full("details", Gtk.StackTransitionType.SLIDE_LEFT)
        self.title.grab_focus()
        rev = self.revision
        future = self.ui.pool.submit(Project.inspect, path)
        future.add_done_callback(lambda f: GLib.idle_add(self.refresh, f, rev))

    def focus_changed(self, _: Gtk.Window, focus: Gtk.Widget | None) -> None:
        for control in self.pick_order + self.detail_order:
            current = focus is not None and (focus is control or focus.is_ancestor(control))
            set_class(control, "current-field", current)
            if not current and isinstance(control, Gtk.Entry):
                control.select_region(0, 0)

    def key(self, win: Gtk.Window, event: Gdk.EventKey) -> bool:
        key = event.keyval
        if self.busy or self.closing:
            return True
        if self.pages.get_visible_child_name() == "browse":
            if key == Gdk.KEY_Escape:
                self.show_picker()
                return True
            return False  # Let GTK navigate folders and handle location entry.
        focus = win.get_focus()
        combos = [self.mode, self.choice, self.initial_app]
        if any(c.get_property("popup-shown") for c in combos):
            return False
        if key == Gdk.KEY_Escape:
            if self.picking:
                self.dismiss()
            else:
                self.show_picker()
            return True
        enter = key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter)
        if self.picking and self.selector.move(key):
            return True
        if enter and event.state & Gdk.ModifierType.CONTROL_MASK:
            if event.state & Gdk.ModifierType.SHIFT_MASK:
                return False
            self.create()
            return True
        if (
            (enter or key == Gdk.KEY_space)
            and isinstance(focus, Gtk.Button)
            and focus
            in (
                self.selector.browse_button,
                self.selector.go,
                self.submit,
                self.close,
            )
        ):
            focus.clicked()
            return True
        if enter:
            if self.picking:
                self.selector.accept()
            else:
                self.create()
            return True
        if focus and key in (Gdk.KEY_Up, Gdk.KEY_Down) and not event.state & Gdk.ModifierType.MOD1_MASK:
            for combo in combos:
                if focus is combo or focus.is_ancestor(combo):
                    model = combo.get_model()
                    if model and len(model):
                        step = 1 if key == Gdk.KEY_Down else -1
                        combo.set_active((combo.get_active() + step) % len(model))
                    return True
        if key in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
            order = [
                w
                for w in (self.pick_order if self.picking else self.detail_order)
                if w.is_sensitive()
                and (w not in (self.mode, self.choice) or self.reveal.get_reveal_child())
            ]
            index = next(
                (i for i, w in enumerate(order) if focus and (focus is w or focus.is_ancestor(w))), 0
            )
            step = -1 if event.state & Gdk.ModifierType.SHIFT_MASK or key == Gdk.KEY_ISO_Left_Tab else 1
            order[(index + step) % len(order)].grab_focus()
            return True
        return False

    def report(self, message: str, detail: str) -> None:
        detail = " ".join(detail.splitlines())
        for line, value in ((self.status, message), (self.detail, detail)):
            line.set_text(value)
            line.set_tooltip_text(value)

    def refresh(self, future: Future[Project], rev: int) -> None:
        if self.closing or rev != self.revision:
            return
        self.inspecting = False
        try:
            project = future.result()
        except (ValueError, OSError, RuntimeError) as exc:
            self.show_picker()
            self.notify_error("Cannot open project", str(exc))
            return
        self.mode.remove_all()
        self.mode.append("current", "Current checkout")
        if project.worktrees:
            self.mode.append("existing", "Existing worktree")
        if project.branches:
            self.mode.append("new", "New worktree")
        self.project = project
        self.mode.set_active(0)
        self.git.set_sensitive(True)
        show_git = bool(project.worktrees or project.branches or project.branch)
        self.reveal.set_reveal_child(show_git)
        self.submit.set_sensitive(True)
        self.preview()
        if self.pending_submit:
            self.create()

    def choices(self, *_: object) -> None:
        mode = self.mode.get_active_id()
        project = self.project
        if not mode or not project:
            return
        self.choice.remove_all()
        titles = {"current": "BRANCH", "existing": "WORKTREE", "new": "BASE BRANCH"}
        self.choice_label.set_text(titles[mode])
        self.choice.set_sensitive(mode != "current")
        if mode == "current":
            self.choice.append("current", project.branch or "Detached HEAD")
        else:
            for val in project.branches if mode == "new" else project.worktrees:
                text = val.removeprefix("refs/heads/").removeprefix("refs/remotes/")
                self.choice.append(val, text)
        self.choice.set_active(0)

    def preview(self, *_: object) -> None:
        if not self.project or self.busy:
            return
        mode, choice = self.mode.get_active_id(), self.choice.get_active_id()
        if not mode or not choice:
            return
        self.choice.set_tooltip_text(choice)
        target = self.project.path
        controller = self.initial_app.get_active_id()
        if not controller:
            return
        self.initial_app.set_tooltip_text(controller)
        self.title.set_placeholder_text(self.ui.catalogue.default_title(str(target), controller))
        message = f"Open {controller}"
        if mode == "existing":
            target = Path(choice)
        elif mode == "new":
            target = worktree_path(self.task_id)
            message = f"Create branch atowm/{self.task_id} from {self.choice.get_active_text()}"
        self.report(message, str(target))

    def create(self, *_: object) -> None:
        if self.busy or self.closing:
            return
        if self.picking:
            path = self.selector.selected_path()
            if path is None:
                self.choose(None)
            else:
                self.launch(Path(path), next(iter(self.ui.controllers)))
            return
        if not self.project:
            self.pending_submit = self.inspecting
            if not self.inspecting:
                self.show_picker()
            return
        mode, choice = self.mode.get_active_id(), self.choice.get_active_id()
        controller = self.initial_app.get_active_id()
        if not mode or not controller or (mode != "current" and not choice):
            return
        self.launch(
            self.project.path,
            controller,
            mode=mode,
            choice=choice,
            title=self.title.get_text().strip(),
        )

    def launch(
        self,
        path: Path,
        controller: str,
        *,
        mode: str = "current",
        choice: str | None = None,
        title: str = "",
    ) -> None:
        c, task_id = self.ui.catalogue, self.task_id
        argv = self.ui.controllers[controller]
        self.busy = True
        controls = (
            (self.selector.page, self.close)
            if self.picking
            else (self.fields, self.back, self.close, self.submit)
        )
        for control in controls:
            control.set_sensitive(False)
        if self.picking:
            self.selector.hint.set_text("Opening workspace…")
        else:
            self.report(
                "Creating worktree…" if mode == "new" else "Opening workspace…", self.detail.get_text()
            )

        def checkout() -> Path:
            if mode == "current":
                return directory(path)
            return Project.inspect(path).checkout(mode, choice, task_id)

        def complete(future: Future[Path]) -> None:
            self.busy = False
            try:
                cwd = future.result()
                project = str(cwd if mode == "current" else path)
                name = title or c.default_title(project, controller)
                task = Task(task_id, name, project, str(cwd), argv)
                c.add(task, register=True)
            except (OSError, ValueError, RuntimeError) as exc:
                for control in controls:
                    control.set_sensitive(True)
                if self.picking:
                    self.selector.update_actions()
                    self.selector.entry.grab_focus()
                else:
                    self.preview()
                    self.title.grab_focus()
                self.notify_error("Could not create workspace", str(exc))
                return
            self.dismiss(after=lambda: self.ui.open(task))

        future = self.ui.pool.submit(checkout)
        future.add_done_callback(lambda f: GLib.idle_add(complete, f))
