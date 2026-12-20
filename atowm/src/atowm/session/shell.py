"""Task catalogue, native Sway workspaces and the persistent layer-shell rail."""

from __future__ import annotations

import fcntl
import json
import os
import signal
import subprocess
import tempfile
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from atowm.model import DEFAULT_TERMINAL, RUN_ACTIONS, SECTIONS, Catalogue, Task, Tile, View, uid
from atowm.notifications.center import Notifications
from atowm.notifications.feed import Policy
from atowm.notifications.inbox import Inbox
from atowm.projects import directory
from atowm.scopes import native
from atowm.scopes.agent import AgentWindow
from atowm.scopes.control import Control
from atowm.scopes.desktop import Desktop
from atowm.scopes.protocol import EDITS, Request
from atowm.session import outputs, sway
from atowm.session.closing import Closing
from atowm.session.launcher import Launcher
from atowm.session.placement import Placement
from atowm.session.targets import select_tab, tabs, workspaces
from atowm.status.capture import Source
from atowm.status.controls import Controls
from atowm.status.power import PowerMode
from atowm.status.topbar import BarOptions, TopBars
from atowm.theme import load_theme
from atowm.ui.bindings import Gdk, GLib, Gtk, Layer
from atowm.ui.guide import Guide
from atowm.ui.motion import Transition, enabled
from atowm.ui.overlay import Overlay
from atowm.ui.shortcuts import LEGEND, Help
from atowm.ui.widgets import box, button, label, menu
from atowm.workspaces import rail
from atowm.workspaces.activity import Activity
from atowm.workspaces.create import Create
from atowm.workspaces.history import ConfirmClose, History
from atowm.workspaces.switcher import Switcher


class Shell:
    def __init__(
        self,
        runtime: Path,
        controllers: dict[str, list[str]],
        policy: Policy | None = None,
        *,
        status_items: list[str] | None = None,
        bar_options: BarOptions = BarOptions(),
    ) -> None:
        self.catalogue = Catalogue()
        self.runtime, self.controllers = runtime, controllers
        self.views: dict[str, View] = {}
        self.desktops: dict[str, Desktop] = {}
        self.agents: dict[str, AgentWindow] = {}
        self.pending: dict[int, tuple[Task | None, int | None, subprocess.Popen[bytes]]] = {}
        self.placements: set[Placement] = set()
        self.closing: dict[str, Closing] = {}
        self.prompt: Overlay | None = None
        self.guide: Guide | None = None
        self.current: Task | None = None
        self.monitors = rail.Monitors()
        self.visible: dict[str, str] = {}
        self.focused = ""
        self.form: Create | None = None
        self.help: Help | None = None
        self.pool = ThreadPoolExecutor(max_workers=8)
        self.activity = Activity(self.catalogue, self.pool)
        self.control = Control(runtime / "control", self, GLib.idle_add)
        self.control.start()
        win = self.window = Gtk.Window(title="atowm", decorated=False)
        Layer.init_for_window(win)
        Layer.set_namespace(win, "atowm")
        Layer.set_layer(win, Layer.Layer.TOP)
        Layer.set_keyboard_mode(win, Layer.KeyboardMode.NONE)
        for edge in (Layer.Edge.LEFT, Layer.Edge.TOP, Layer.Edge.BOTTOM):
            Layer.set_anchor(win, edge, True)
        Layer.auto_exclusive_zone_enable(win)
        outputs.place(win, outputs.leftmost(win.get_display()))
        self.rail = rail.Rail(self.toggle)
        win.add(self.rail)
        rail_body = self.rail.body
        self.sections = {name: rail.Section(name, self.catalogue) for name in SECTIONS}
        for name, group in self.sections.items():
            # Only Active takes the spare height, even when its rows are folded.
            rail_body.pack_start(group, name == "Active", True, 0)
        legend = box(True, 3, "legend")
        for shortcut, title in LEGEND:
            row = box()
            row.pack_start(label(title), True, True, 0)
            row.add(label(shortcut, "shortcut"))
            legend.add(row)
        rail_body.add(legend)
        self.events = sway.Events(GLib.idle_add, self.event)
        self.rail.show_all()
        self.rail.collapse(self.catalogue.appearance.get("collapsed", True))
        win.show()
        self.bars = TopBars(
            self.catalogue, self.pool, self.action, status_items or [], options=bar_options
        )
        self.bars.sync(outputs.monitors(win.get_display()))
        if os.environ.pop("ATOWM_LOGIN_ANIMATION", "") == "1" and enabled(self.catalogue):
            # Reserve the final geometry immediately, then reveal the chrome.
            for surface in (win, *(bar.window for bar in self.bars.views.values())):
                surface.set_opacity(0)
                Transition(surface, surface.set_opacity).play(1, 280)
        self.notifications = Notifications(self, policy or Policy())
        self.sync(force=True)
        self.monitor_signal = win.get_screen().connect("monitors-changed", self.reposition)

    def reposition(self, *_: object) -> None:
        display = self.window.get_display()
        monitors = outputs.monitors(display)
        if self.prompt and Layer.get_monitor(self.prompt.window) not in monitors:
            # An unmapped surface no longer gets frame ticks for a dismissal.
            if isinstance(self.prompt, Inbox):
                self.notifications.end_review()
            self.prompt.window.destroy()
            self.clear_prompt()
        self.notifications.previews.hide()
        outputs.place(self.window, outputs.leftmost(display))
        self.bars.sync(monitors)
        if self.guide:
            self.guide.close()
        self.sync()

    def toggle(self) -> None:
        collapsed = self.rail.get_visible_child() == self.rail.body
        self.rail.collapse(collapsed)
        self.catalogue.appearance["collapsed"] = collapsed
        self.catalogue.save()

    def create(self) -> None:
        if not self.form:
            Create(self)

    def clear_form(self) -> None:
        self.form = None

    def history_changed(self) -> None:
        if isinstance(self.prompt, History):
            self.prompt.refresh()

    def clear_prompt(self) -> None:
        self.prompt = None

    def clear_help(self) -> None:
        self.help = None

    def event(self, event: sway.Event) -> None:
        if event.get("change") == "reload":
            for item in self.bars.items.values():
                item.reload()
        binding = event.get("binding", {}).get("command", "").removeprefix("focus, ")
        if self.guide and (
            event.get("change") in ("new", "close", "move", "floating", "reload", "fullscreen_mode")
            or ("current" in event and event.get("change") == "focus")
            or (binding and not binding.startswith("nop atowm-"))
        ):
            self.guide.close()
        if binding.startswith("nop atowm-"):
            self.action(binding[10:])
        elif "current" in event or event.get("change") in ("reload", "unspecified"):
            self.sync()
        elif event.get("change") == "new" and "container" in event:
            node = event["container"]
            pending = self.pending.pop(node.get("pid", -1), None)
            if pending:
                task, anchor, _ = pending
                root = sway.subtree(task) if task else sway.query("get_tree")
                if task and node["id"] not in {n["id"] for n in sway.windows(root)}:
                    sway.command(
                        f"[con_id={int(node['id'])}] move container to workspace {sway.workspace(task)}"
                    )
                if anchor:
                    sway.place_tab(root, anchor, node["id"])
        elif event.get("change") == "close" and "container" in event:
            self.remove_empty_homes()
        elif event.get("change") == "exit":
            Gtk.main_quit()

    def home(self) -> None:
        title = self.catalogue.default_title("", "Home")
        task = Task(uid(), title, "", str(Path.home()), [DEFAULT_TERMINAL])
        self.catalogue.add(task)
        self.open(task)

    def remove_empty_homes(self) -> None:
        homes = [t for t in self.catalogue.tasks if not t.project and t.id not in self.closing]
        if not homes:
            return
        tree = sway.query("get_tree")
        occupied = {n["name"] for n in sway.nodes(tree) if n["type"] == "workspace" and sway.windows(n)}
        for task in homes:
            if sway.workspace(task) in occupied or self.launching(task):
                continue
            self.control.forget(task)
            self.catalogue.close(task)
            self.notifications.acknowledge(task)
            self.sync(force=True)

    def sync(self, force: bool = False) -> None:
        workspaces = sway.query("get_workspaces")
        visible = {w["name"]: w["output"] for w in workspaces if w["visible"]}
        active = next((w["name"] for w in workspaces if w["focused"]), "")
        if not force and active == self.focused and visible == self.visible:
            return
        for output in sorted(visible.values()):
            self.monitors.register(output)
        changed = active != self.focused
        self.visible = visible
        self.focused = active
        task = next((t for t in self.catalogue.tasks if sway.workspace(t) == active), None)
        if task and task != self.current:
            self.activate(task)
        self.current = task
        self.sidebar(changed=changed)

    def action(self, action: str, monitor: Gdk.Monitor | None = None) -> None:
        if action in ("microphone", "camera"):
            # Cancel a pending Super-release selection, but leave dialogs open.
            if self.guide:
                self.guide.close()
            source = Source.MIC if action == "microphone" else Source.CAMERA
            return self.bars.capture_controls[source].toggle()
        if self.form:
            return
        if action == "super-release":
            if self.guide:
                self.guide.release()
            return
        if action == "super-hold":
            if self.prompt or self.help or self.guide:
                return
            action = "workspaces"
        if action in ("workspace-previous", "workspace-next"):
            if not self.guide:
                self.action("workspaces")
            action = "guide-previous" if action == "workspace-previous" else "guide-next"
        if guide := self.guide:
            if action.isdigit():
                return guide.select(int(action))
            if action == "guide-previous":
                return guide.browse(guide.index - 1)
            if action == "guide-next":
                return guide.browse(guide.index + 1)
            if action == "guide-accept":
                return guide.confirm()
            guide.close()
            if action == "hide-notifications":
                return
        if action.startswith("guide-"):
            return
        if action == "hide-notifications":
            if isinstance(self.prompt, Inbox):
                self.prompt.dismiss()
            else:
                self.notifications.previews.hide()
            return
        if action in ("workspaces", "panes", "tabs"):
            # Never defer a hold until after an exit animation. Its release
            # may already have arrived by then.
            if isinstance(self.prompt, ConfirmClose):
                return
            if overlay := self.help or self.prompt:
                if overlay.busy or overlay.closing:
                    return
                if isinstance(overlay, Inbox):
                    self.notifications.end_review()
                overlay.window.destroy()
                overlay.on_close()
                self.window.get_display().sync()
            self.notifications.previews.hide()
            self.guide = Guide(self, action)
            return
        if self.prompt:
            if (
                (action == "history" and isinstance(self.prompt, History))
                or (action == "controls" and isinstance(self.prompt, Controls))
                or (action == "power" and isinstance(self.prompt, PowerMode))
                or (action == "apps" and isinstance(self.prompt, Launcher))
                or (action == "switch" and isinstance(self.prompt, Switcher))
                or (action == "inbox" and isinstance(self.prompt, Inbox))
            ):
                self.prompt.dismiss()
            elif action == "new" and isinstance(self.prompt, Switcher):
                self.prompt.dismiss(after=self.create)
            return
        if self.help:
            self.help.dismiss(after=None if action == "help" else lambda: self.action(action, monitor))
            return
        if action == "inbox":
            self.notifications.open(monitor=monitor)
            return
        if action in ("new", "home", "controls", "power", "apps", "switch", "history", "help", "close-workspace"):
            self.notifications.previews.hide()
        if action == "power":
            self.prompt = PowerMode(self, monitor)
            return
        if action == "controls":
            self.prompt = Controls(self, monitor)
            return
        if action == "help":
            self.help = Help(self)
            return
        if action.isdigit():
            targets = workspaces(self, sway.query("get_tree"))
            if 1 <= int(action) <= len(targets):
                targets[int(action) - 1].focus(self)
            return
        if action == "apps":
            self.prompt = Launcher(self)
            return
        if action == "switch":
            self.prompt = Switcher(self)
            return
        if action == "history":
            self.prompt = History(self)
            return
        if action == "close-workspace":
            self.prompt = ConfirmClose(self, self.current)
            return
        if action == "home":
            return self.home()
        if action == "new":
            return self.create()
        if action == "sidebar":
            return self.toggle()
        if action == "close-tab":
            return sway.close_tab()
        if action in ("previous-tab", "next-tab"):
            tree = sway.query("get_tree")
            group = tabs(self, tree)
            for index, target in enumerate(group):
                if target.selected:
                    step = 1 if action == "next-tab" else -1
                    return select_tab(self, tree, group[(index + step) % len(group)])
            return
        if action == "tab":
            self.spawn(self.current, [DEFAULT_TERMINAL], tab=True)
            return
        if action in ("horizontal", "vertical"):
            sway.command({"horizontal": "split h", "vertical": "split v"}[action])
        self.spawn(self.current, [DEFAULT_TERMINAL])

    def sidebar(self, *, changed: bool = False) -> None:
        if isinstance(self.prompt, Switcher):
            self.prompt.refresh()

        def build(name: str, task: Task) -> Gtk.Box:
            return self.workspace_row(name, task, changed)

        for section, group in self.sections.items():
            shown: dict[str, Task] = {}
            hidden: dict[str, Task] = {}
            for task in self.catalogue.tasks:
                if task.section == section:
                    name = sway.workspace(task)
                    (shown if name in self.visible else hidden)[name] = task
            group.refresh(hidden.values(), len(shown))
            group.onscreen.sync(shown, self.visible, self.focused, build)
            group.rows.sync(hidden, self.visible, self.focused, build)

    def workspace_row(self, name: str, task: Task, changed: bool) -> Gtk.Box:
        output = self.visible.get(name)
        focused = name == self.focused
        row = box(style="selected" if output else "row")
        if output:
            if not focused:
                row.get_style_context().add_class("secondary-output")
            row.add(
                self.monitors.stripe(output, focused, focused and changed and enabled(self.catalogue))
            )
        else:
            gutter = box()
            gutter.set_size_request(3, -1)
            row.add(gutter)
        content = Gtk.Overlay()
        open_button = Gtk.Button()
        if output:
            open_button.set_tooltip_text(output + (" · Keyboard focus" if focused else ""))
        open_button.add(self.activity.content(task))
        open_button.connect("clicked", lambda _: self.open(task))
        content.add(open_button)
        actions = button("⋯", lambda b: self.actions(b, task), "Task actions", "actions")
        actions.set_halign(Gtk.Align.END)
        actions.set_valign(Gtk.Align.START)
        content.add_overlay(actions)
        row.pack_start(content, True, True, 0)
        return row

    def actions(self, anchor: Gtk.Button, task: Task) -> None:
        actions = [("Unpin" if task.pinned else "Pin", "pin")]
        if task.attention:
            actions.append(("Dismiss attention", "ack"))
        actions.append(("Wake", "wake") if task.status == "snoozed" else ("Snooze", "snooze"))
        items: list[tuple[str, Callable[[], None]]] = [
            (name, lambda a=action: self.change(task, a)) for name, action in actions
        ]

        def confirm() -> None:
            self.prompt = ConfirmClose(self, task)

        items.append(("Close workspace…", confirm))
        menu(anchor, items)

    def close_workspace(self, task: Task | None, plain_id: int | None = None) -> None:
        key = task.id if task else ""
        if key in self.closing or (task and task not in self.catalogue.tasks):
            return
        if self.guide:
            self.guide.close()
        job = self.closing[key] = Closing(self, task, plain_id)
        job.start()

    def change(self, task: Task, action: str, value: str = "") -> None:
        previous = (task.working, task.outcome)
        task.update(action, value)
        if action in RUN_ACTIONS and previous == (task.working, task.outcome):
            return
        # Running time and working state are intentionally session-only.
        if task.project and (action not in RUN_ACTIONS or task.outcome != previous[1]):
            self.catalogue.save()
        if action == "attention":
            self.notifications.attention(task)
        elif action == "ack":
            self.notifications.acknowledge(task)
        if action == "title" and task.id in self.agents:
            self.agents[task.id].window.set_title(task.title)
        if action == "wake":
            self.open(task)
        elif self.current == task and action == "snooze":
            sway.command("workspace --no-auto-back-and-forth 1")
            self.sync(force=True)
        else:
            self.sidebar()

    def activate(self, task: Task) -> None:
        if task.status == "active" and not task.attention:
            return
        task.update("wake")
        task.update("ack")
        self.catalogue.save()
        self.notifications.acknowledge(task)

    def open(self, task: Task) -> None:
        if task not in self.catalogue.tasks:
            return
        if task.id in self.closing:
            if sway.windows(sway.subtree(task)):
                sway.command("workspace --no-auto-back-and-forth " + sway.workspace(task))
            return
        try:
            directory(task.cwd)
        except ValueError:
            self.notifications.error("Directory unavailable", task.cwd)
            return
        self.activate(task)
        sway.command("workspace --no-auto-back-and-forth " + sway.workspace(task))
        self.sync(force=True)
        if task.agent:
            if task.id not in self.agents:
                self.agents[task.id] = AgentWindow(self, task)
            else:
                self.agents[task.id].window.present()
        elif not self.launching(task) and not sway.windows(sway.subtree(task)):
            self.spawn(task, task.command, controller=True)

    def launching(self, task: Task) -> bool:
        return any(t is task for t, _, _ in self.pending.values()) or any(
            p.task is task for p in self.placements
        )

    def cancel_placements(self, task: Task) -> None:
        for placement in self.placements:
            if placement.task is task:
                placement.cancel()

    def spawn(
        self,
        task: Task | None,
        argv: list[str],
        *,
        tab: bool = False,
        controller: bool = False,
        cwd: str | None = None,
        placement: Placement | None = None,
    ) -> int | None:
        if task and task.id in self.closing:
            return None
        anchor = sway.prepare_tab() if tab else None
        cwd = cwd or (task.cwd if task else str(Path.home()))
        variables: dict[str, str] = {}
        try:
            if task:
                variables = self.control.grant_native(task, controller=controller)
            env = {**os.environ, **variables, "PWD": cwd}
            process = (
                placement.spawn(argv, env)
                if placement
                else subprocess.Popen(argv, cwd=cwd, start_new_session=True, env=env)
            )
        except (OSError, ValueError) as e:
            if task and variables:
                self.control.ended(task, variables["ATOWM_TOKEN"], launched=False)
            if placement:
                placement.channel.close()
                raise
            self.notifications.error("Could not launch application", str(e))
            return
        if placement:
            self.placements.add(placement)
        elif task or anchor:
            self.pending[process.pid] = (task, anchor, process)

        def finished() -> None:
            pending = None if placement else self.pending.pop(process.pid, None)
            if pending and task and not task.project:
                self.remove_empty_homes()
            if task:
                self.control.ended(task, variables["ATOWM_TOKEN"])

        def placed() -> None:
            if placement:
                self.placements.discard(placement)
                if task and not task.project:
                    self.remove_empty_homes()

        def reap() -> None:
            if placement:
                placement.wait(process)
                GLib.idle_add(placed)
                placement.reap(process)
            else:
                process.wait()
            GLib.idle_add(finished)

        threading.Thread(target=reap, daemon=True).start()
        return process.pid

    def native_request(self, task: Task, req: Request) -> object:
        op = req["op"]
        if op in ("tree", "windows"):
            return sway.subtree(task)
        if (op in EDITS or op in ("tab", "split")) and task.id in self.closing:
            raise ValueError("Workspace is closing")
        if op in EDITS or op in ("wm", "capture", "type", "key", "click"):
            return native.operate(task, req)
        if op not in ("tab", "split"):
            raise ValueError("This operation requires an independent display")
        if "anchor" in req:
            placement = Placement(task, req)
            self.spawn(task, req["command"], placement=placement)
            return placement.result
        if not sway.focus_path(sway.subtree(task)):
            raise ValueError("Focus this workspace before opening native windows")
        if op == "split":
            sway.command({"horizontal": "split h", "vertical": "split v"}[req["axis"]])
        return self.spawn(task, req["command"], tab=op == "tab")

    def launch(
        self, task: Task, tile: Tile, argv: list[str], axis: str | None, *, background: bool = False
    ) -> dict[str, str]:
        return self.agents[task.id].launch(task, tile, argv, axis, background=background)

    def shutdown(self) -> None:
        for placement in self.placements:
            placement.cancel()
        if self.guide:
            self.guide.close()
        for job in self.closing.values():
            GLib.source_remove(job.timer)
        self.window.get_screen().disconnect(self.monitor_signal)
        self.notifications.stop()
        self.bars.stop()
        self.activity.stop()
        self.events.close()
        self.control.close()
        for agent in self.agents.values():
            for screen in list(agent.screens.values()):
                screen.close()
            agent.screens.clear()
        for desktop in list(self.desktops.values()):
            self.pool.submit(desktop.stop)
        self.pool.shutdown(wait=True)


def run(config: Path | None) -> None:
    settings = json.loads(config.read_text()) if config else {}
    controllers = settings.get("controllers", {"Terminal": [DEFAULT_TERMINAL]})
    policy = Policy(**settings.get("notifications", {}))
    load_theme()
    base = Path(os.environ["XDG_RUNTIME_DIR"])
    with (
        (base / "atowm.lock").open("w") as lock,
        tempfile.TemporaryDirectory(dir=base, prefix="at-") as tmp,
    ):
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        shell = Shell(
            Path(tmp),
            controllers,
            policy,
            status_items=settings.get("statusItems"),
            bar_options=BarOptions.from_settings(settings.get("topBar", {})),
        )

        def quit_session() -> bool:
            Gtk.main_quit()
            return False

        for sig in (signal.SIGTERM, signal.SIGINT):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, quit_session)
        try:
            Gtk.main()
        finally:
            shell.shutdown()
