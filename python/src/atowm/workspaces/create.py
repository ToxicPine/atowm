"""Keyboard-first workspace creation, from project discovery to launch."""

from __future__ import annotations

from concurrent.futures import Future
from pathlib import Path
from typing import TYPE_CHECKING

from atowm.model import Task, uid
from atowm.projects import Project
from atowm.ui.bindings import Gdk, GLib, Gtk, Pango
from atowm.ui.motion import enabled
from atowm.ui.overlay import Overlay
from atowm.ui.widgets import box, button, label, picker
from atowm.workspaces.selector import Selector, short_path

if TYPE_CHECKING:
    from atowm.session.shell import Shell


class Create(Overlay):
    def __init__(self, ui: Shell) -> None:
        super().__init__(ui, "Workspace", "atowm-create", 528, ui.clear_form)
        frame = self.body
        ui.form = self
        self.picking = True
        self.revision = 0
        self.pending_submit = False
        self.inspecting = False
        self.task_id = uid()
        self.project: Project | None = None
        self.pages = Gtk.Stack()
        self.pages.set_homogeneous(False)
        self.pages.set_transition_duration(135 if enabled(ui.catalogue) else 0)
        self.pages.set_interpolate_size(True)
        frame.add(self.pages)
        projects = ui.catalogue.projects.copy()
        if ui.current and ui.current.project in projects:
            projects.remove(ui.current.project)
            projects.insert(0, ui.current.project)
        self.selector = Selector(projects, self.choose)
        self.pages.add_named(self.selector.page, "pick")
        details = box(True)
        self.pages.add_named(details, "details")
        body = self.fields = box(True, 12, "fields")
        details.add(body)
        self.back = button("", self.show_picker, "Change project  ·  Esc", "back")
        path_label = self.back.get_child()
        assert isinstance(path_label, Gtk.Label)
        self.path_label = path_label
        path_label.set_xalign(0)
        path_label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        path_label.set_max_width_chars(48)
        body.add(self.back)

        def field(title: str, widget: Gtk.Widget) -> None:
            group = box(True, 5)
            caption = label(title.upper(), "field")
            caption.set_mnemonic_widget(widget)
            group.add(caption)
            group.add(widget)
            body.add(group)

        self.title = Gtk.Entry(placeholder_text="Use project name")
        field("Workspace name", self.title)

        self.git = box(spacing=12)
        self.reveal = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN)
        self.reveal.set_transition_duration(150 if enabled(ui.catalogue) else 0)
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
        for cell in self.choice.get_cells():
            cell.set_property("ellipsize", Pango.EllipsizeMode.MIDDLE)
            cell.set_property("max-width-chars", 20)

        self.controller = picker((k, k) for k in ui.controllers)
        self.agent = Gtk.CheckButton(label="Independent display")
        self.agent.set_tooltip_text("Allow background capture and input on a separate Wayland seat")
        launch = box(spacing=12)
        launch.set_homogeneous(True)
        launch.add(self.controller)
        launch.add(self.agent)
        self.controller.get_accessible().set_name("Controller")
        field("Controller", launch)

        summary = box(True, 4, "summary")
        self.status = label("", "status", 54)
        self.detail = label("", "destination", 58)
        self.detail.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        summary.add(self.status)
        summary.add(self.detail)
        details.add(summary)
        actions = box(spacing=10, style="actions")
        actions.pack_start(label("Tab  Move     ↑ ↓  Select", "keys"), True, True, 0)
        self.cancel = button("Back   Esc", self.show_picker, style="secondary")
        self.submit = button("Create   Ctrl+↵", self.create, "Ctrl+Enter from any field", "primary")
        actions.add(self.cancel)
        actions.add(self.submit)
        details.add(actions)
        self.mode.connect("changed", self.choices)
        self.choice.connect("changed", self.preview)
        self.agent.connect("toggled", self.preview)
        self.controller.connect("changed", self.preview)
        self.pick_order: list[Gtk.Widget] = [
            self.selector.entry,
            self.selector.browse_button,
            self.selector.go,
        ]
        self.detail_order: list[Gtk.Widget] = [
            self.title,
            self.mode,
            self.choice,
            self.controller,
            self.agent,
            self.cancel,
            self.submit,
        ]
        self.window.connect("set-focus", self.focus_changed)
        self.show(self.selector.entry)
        # Keep the search entry anchored as the filtered list gets shorter.
        self.initial_height = self.selector.page.get_preferred_height()[1]
        self.selector.entry.connect("changed", self.anchor_search)

    def anchor_search(self, *_: object) -> None:
        height = self.selector.page.get_preferred_height()[1]
        self.bottom_inset = max(0, self.initial_height - height) if self.picking else 0
        self.pose(self.transition.value)

    def show_picker(self, *_: object) -> None:
        if self.busy or self.closing:
            return
        self.revision += 1
        self.pending_submit = False
        self.picking = True
        self.anchor_search()
        self.pages.set_visible_child_full("pick", Gtk.StackTransitionType.SLIDE_RIGHT)
        self.selector.entry.grab_focus()
        self.selector.entry.select_region(0, -1)

    def choose(self, path: str | None) -> None:
        if self.busy or self.closing or not self.picking:
            return
        if path is None:
            self.dismiss(after=self.ui.home)
            return
        self.picking = False
        self.anchor_search()
        self.path_label.set_text("‹   " + short_path(path))
        self.back.set_tooltip_text(path)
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
            style = control.get_style_context()
            if focus and (focus is control or focus.is_ancestor(control)):
                style.add_class("current-field")
            else:
                style.remove_class("current-field")
                if isinstance(control, Gtk.Entry):
                    control.select_region(0, 0)

    def key(self, win: Gtk.Window, event: Gdk.EventKey) -> bool:
        key = event.keyval
        if self.busy or self.closing:
            return True
        focus = win.get_focus()
        combos = [self.mode, self.choice, self.controller]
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
        if not self.picking and enter and event.state & Gdk.ModifierType.CONTROL_MASK:
            self.create()
            return True
        if (
            (enter or key == Gdk.KEY_space)
            and isinstance(focus, Gtk.Button)
            and focus
            in (
                self.selector.browse_button,
                self.selector.go,
                self.agent,
                self.cancel,
                self.submit,
                self.close,
                self.back,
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

    def report(self, message: str, detail: str, *, error: bool = False) -> None:
        self.status.set_name("error" if error else "summary-title")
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
            self.reveal.set_reveal_child(False)
            self.report("Cannot open project", str(exc), error=True)
            self.pending_submit = False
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
        controller = self.controller.get_active_id()
        display = " on an independent display" if self.agent.get_active() else ""
        message = f"Open {controller}{display}"
        if mode == "existing":
            target = Path(choice)
        elif mode == "new":
            target = self.ui.catalogue.path / "worktrees" / self.task_id
            message = f"Create branch atowm/{self.task_id} from {self.choice.get_active_text()}"
        self.report(message, str(target))

    def create(self, *_: object) -> None:
        if self.busy or self.closing:
            return
        if not self.project:
            self.pending_submit = self.inspecting
            if not self.inspecting:
                self.show_picker()
            return
        c, task_id = self.ui.catalogue, self.task_id
        path = self.project.path
        mode, choice = self.mode.get_active_id(), self.choice.get_active_id()
        controller = self.controller.get_active_id()
        if not mode or not controller or not choice:
            return
        name = self.title.get_text().strip() or path.name or str(path)
        argv = self.ui.controllers[controller]
        independent = self.agent.get_active()
        self.busy = True
        self.fields.set_sensitive(False)
        for control in (self.close, self.cancel, self.submit):
            control.set_sensitive(False)
        self.report(
            "Creating worktree…" if mode == "new" else "Opening workspace…", self.detail.get_text()
        )

        def checkout() -> Path:
            return Project.inspect(path).checkout(mode, choice, task_id, c.path)

        def complete(future: Future[Path]) -> None:
            self.busy = False
            try:
                cwd = future.result()
                task = Task(task_id, name, str(path), str(cwd), argv, agent=independent)
                c.add(task, register=True)
            except (OSError, ValueError, RuntimeError) as exc:
                self.fields.set_sensitive(True)
                for control in (self.close, self.cancel, self.submit):
                    control.set_sensitive(True)
                self.report("Could not create workspace", str(exc), error=True)
                self.title.grab_focus()
                return
            self.dismiss(after=lambda: self.ui.open(task))

        future = self.ui.pool.submit(checkout)
        future.add_done_callback(lambda f: GLib.idle_add(complete, f))
