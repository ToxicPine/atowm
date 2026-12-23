"""Task catalogue, native Sway workspaces and the persistent layer-shell rail."""

from __future__ import annotations

import fcntl
import logging
import secrets
import signal
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from atowm_common.events import event_path
from atowm_viewer import Target
from atowm_viewer.client import RemoteApp, RemoteSession

from atowm import integrations
from atowm.clipboard.dialog import ClipboardDialog
from atowm.clipboard.watch import Clipboard
from atowm.codex.access import Access, SignIn
from atowm.environment import Environment
from atowm.model import SECTIONS, Catalogue, Task, terminal_command
from atowm.notifications.center import Notifications
from atowm.notifications.feed import Notice
from atowm.notifications.inbox import Inbox
from atowm.reading import Failed, Reading, Ready
from atowm.scopes import native
from atowm.scopes.control import Control
from atowm.scopes.protocol import EDITS, GESTURES, Request
from atowm.session import outputs, sway
from atowm.session.closing import Closing
from atowm.session.cooperative import Cooperative, coordinate
from atowm.session.desktops import Desktops
from atowm.session.events import DesktopEvents
from atowm.session.launcher import Launcher, LocalApps
from atowm.session.menu import SessionMenu
from atowm.session.origins import Origins
from atowm.session.panes import select_tab, tabs
from atowm.session.placement import Placement
from atowm.session.ssh import Connections
from atowm.session.topics import topics
from atowm.settings import Settings
from atowm.status.capture import Source
from atowm.status.controls import Controls
from atowm.status.keyboard import KeyboardPicker
from atowm.status.network import Connection
from atowm.status.power import PowerMode
from atowm.status.state import SystemState
from atowm.status.topbar import TopBars
from atowm.theme import load_theme
from atowm.ui.bindings import Gdk, GLib, Gtk, Layer
from atowm.ui.motion import Transition, enabled
from atowm.ui.overlay import Overlay
from atowm.ui.shortcuts import Help
from atowm.workspaces import rail
from atowm.workspaces.activity import Activity
from atowm.workspaces.composer import TakeAction
from atowm.workspaces.create import Create
from atowm.workspaces.guide import Guide
from atowm.workspaces.history import ConfirmClose, History
from atowm.workspaces.presets import Layout, local_command
from atowm.workspaces.recovery import Recovery
from atowm.workspaces.switcher import Switcher

PRIVACY = {"microphone": Source.MIC, "camera": Source.CAMERA}
GUIDES = ("workspaces", "panes", "tabs")
WORKSPACE_STEPS = {"workspace-previous": "guide-previous", "workspace-next": "guide-next"}
GUIDE_STEPS = {"guide-previous": -1, "guide-next": 1}
BROWSE = {*WORKSPACE_STEPS, *GUIDE_STEPS, "0"}
UNCOMMITTED = {*GUIDES, *BROWSE, "super-hold"}
SPLITS = {"horizontal": "split h", "vertical": "split v"}
# Each shortcut opens its dialog, or closes it when it is already in front.
DIALOGS: dict[str, type[Overlay]] = {
    "apps": Launcher,
    "take-action": TakeAction,
    "clipboard": ClipboardDialog,
    "controls": Controls,
    "history": History,
    "inbox": Inbox,
    "keyboard": KeyboardPicker,
    "power": PowerMode,
    "recover": Recovery,
    "session": SessionMenu,
    "switch": Switcher,
}


class Shell:
    def __init__(self, runtime: Path, environment: Environment, settings: Settings = Settings()) -> None:
        self.environment = environment
        self.keys = keys = settings.keys
        self.autocomplete = settings.autocomplete
        self.take_action = settings.take_action
        self.catalogue = Catalogue(environment.state)
        self.presets = dict(settings.presets)
        self.default_presets = dict(settings.default_presets)
        self.starting: dict[int, Layout] = {}
        self.pending: dict[int, tuple[Task, int | None, subprocess.Popen[bytes]]] = {}
        self.viewers: dict[str, tuple[RemoteSession, subprocess.Popen[bytes]]] = {}
        self.placements: set[Placement] = set()
        self.closing: dict[str, Closing | Cooperative] = {}
        self.hosts: dict[str, subprocess.Popen[bytes]] = {}
        self.prompt: Overlay | None = None
        self.guide: Guide | None = None
        self.recent: list[Task] = []  # Most recently focused first, once per open workspace.
        self.monitors = rail.Monitors()
        self.visible: dict[str, str] = {}
        self.form: Create | None = None
        self.help: Help | None = None
        self.pool = ThreadPoolExecutor(max_workers=8)
        self.codex_access = (
            Access(self.pool, self.take_action.codexHome, self.autocomplete.codexHome)
            if self.take_action.enable
            else None
        )
        self.control = Control(runtime / "control", self, GLib.idle_add)
        self.control.start()
        win = self.window = Gtk.Window(title="atowm", decorated=False)
        Layer.init_for_window(win)
        Layer.set_namespace(win, "atowm")
        Layer.set_layer(win, Layer.Layer.TOP)
        Layer.set_keyboard_mode(win, Layer.KeyboardMode.NONE)
        for edge in (Layer.Edge.LEFT, Layer.Edge.BOTTOM):
            Layer.set_anchor(win, edge, True)
        win.set_name("sidebar")
        win.set_visual(win.get_screen().get_rgba_visual())
        outputs.place(win, outputs.leftmost(win.get_display()))
        self.rail = rail.Rail(win, self.catalogue, self.toggle, settings.sidebar, keys)
        self.sections = self.rail.sections
        win.add(self.rail)
        self.rail.show_all()
        self.rail.collapse(self.catalogue.appearance.get("collapsed", True))
        self.items = integrations.load(settings.status_items, keys)
        self.system = SystemState(
            self.device_error,
            environment,
            battery=settings.bar.battery_enabled,
            items=tuple(self.items.values()),
            resumed=lambda: self.bars.refresh_clocks(),
        )
        self.focused_monitor: Gdk.Monitor | None = None
        self.notifications = Notifications(self, settings.notifications)
        self.bars = TopBars(
            self.catalogue,
            self.system,
            self.notifications.feed,
            self.action,
            self.items,
            options=settings.bar,
            keys=keys,
        )
        display = environment.applications.get("WAYLAND_DISPLAY", "wayland-0")
        self.desktop_events = DesktopEvents.start(
            event_path(environment.runtime, display), topics(self.system, self.notifications.feed)
        )
        self.local_apps = LocalApps()
        self.origins = Origins(self)
        self.ssh = Connections(self.pool, self.location_changed)
        self.activity = Activity(self.pool, self.ssh, self.location_changed)
        self.bars.sync(outputs.monitors(win.get_display()))
        self.fit_bars()
        if environment.login_animation and enabled(self.catalogue):
            # Reserve the final geometry immediately, then reveal the chrome.
            for surface in (win, *(bar.window for bar in self.bars.views.values())):
                if not surface.get_visible():
                    continue
                surface.set_opacity(0)
                Transition(surface, surface.set_opacity).play(1, 280)
        self.clipboard = (
            Clipboard(settings.clipboard, self.clipboard_changed, environment.runtime)
            if settings.clipboard.enable
            else None
        )
        self.codex_notice = 0
        if self.codex_access:
            self.codex_access.subscribe(self.codex_changed)
        self.network_notice = 0
        self.held_notice = 0
        self.system.link.subscribe(self.network_changed)
        self.desktops = Desktops(self.apply_desktops, self.action, self.notifications.error)
        self.events = sway.Events(GLib.idle_add, self.event)
        # The initial catalogue must be usable before Shell is returned.
        self.sync(force=True)
        self.monitor_signal = win.get_screen().connect("monitors-changed", self.reposition)

    def clipboard_changed(self) -> None:
        if isinstance(self.prompt, ClipboardDialog):
            self.prompt.filter(preserve=True)

    def codex_changed(self, reading: Reading[bool]) -> None:
        if self.codex_notice and isinstance(reading, Ready):
            self.notifications.remove(self.codex_notice)
            self.codex_notice = 0

    def network_changed(self, reading: Reading[Connection]) -> None:
        # One temporary preview per failure, even across retries and new bars.
        # A background lookup respects Do Not Disturb and leaves no unread item.
        if isinstance(reading, Failed):
            if not self.network_notice:
                self.network_notice = self.notifications.push(
                    Notice(
                        "atowm",
                        "Could not check network status",
                        reading.message,
                        internal=True,
                        transient=True,
                    )
                )
        elif self.network_notice:
            self.notifications.remove(self.network_notice)
            self.network_notice = 0

    def device_error(self, title: str, detail: str) -> None:
        if isinstance(self.prompt, (Controls, PowerMode, KeyboardPicker)) and not self.prompt.closing:
            self.prompt.notify_error(title, detail)
        else:
            self.notifications.error(title, detail)

    def reposition(self, *_: object) -> None:
        self.system.schedule(self.system.light.refresh)
        display = self.window.get_display()
        monitors = outputs.monitors(display)
        if self.focused_monitor not in monitors:
            self.focused_monitor = outputs.leftmost(display)
        for overlay in (self.prompt, self.form, self.help):
            if overlay and Layer.get_monitor(overlay.window) not in monitors:
                # An unmapped surface no longer gets frame ticks for a dismissal.
                if isinstance(overlay, Inbox):
                    self.notifications.end_review()
                overlay.window.destroy()
                overlay.on_close()
            elif overlay and not overlay.closing:
                overlay.refit()
        previews = self.notifications.previews
        if previews.window.get_visible():
            if Layer.get_monitor(previews.window) not in monitors:
                previews.unmap()
            previews.render()
        outputs.place(self.window, outputs.leftmost(display))
        self.bars.sync(monitors)
        self.fit_bars()
        if self.guide:
            self.guide.close()
        self.desktops.refresh()

    def toggle(self) -> None:
        collapsed = self.rail.expanded
        try:
            self.catalogue.set_collapsed(collapsed)
        except OSError as error:
            self.notifications.error("Could not save sidebar preference", str(error))
            return
        self.rail.collapse(collapsed)
        self.fit_bars()

    def fit_bars(self) -> None:
        # GTK can request more than Sway's usable width, so use the logical
        # output rectangle and subtract only the expanded rail's reservation.
        sidebar = Layer.get_monitor(self.window) if self.rail.expanded else None
        for monitor, bar in self.bars.views.items():
            bar.refit(monitor.get_geometry().width - (rail.WIDTH if monitor == sidebar else 0))

    def create(self, preset: str = "") -> None:
        if preset and preset not in self.presets:
            self.notifications.error("Unknown workspace preset", preset)
        elif not self.form:
            Create(self, preset)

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
        change = event.get("change")
        if "input" in event:
            if event["input"].get("type") == "keyboard":
                self.system.schedule(self.system.keyboard.refresh)
            return
        if change == "atowm_held":
            self.controller_stayed(event["container"])
            return
        if change == "disconnected":
            self.desktops.supersede()
            if self.guide:
                self.guide.close()
            return
        if event.get("first"):
            # Placements that mapped during a gap will never get another new event.
            if self.pending:
                try:
                    tree = sway.query("get_tree")
                    for node in sway.windows(tree):
                        self.mapped(node, tree)
                except (OSError, ValueError) as error:
                    self.notifications.error("Could not recover window placement", str(error))
            self.desktops.refresh()
            # Also drops the locks of a shell that crashed.
            self.controllers_changed()
        if change in ("reload", "unspecified") or event.get("first"):
            self.system.schedule(self.system.light.refresh)
        if change == "reload" or event.get("first"):
            self.system.schedule(self.system.keyboard.refresh)
        if change == "reload":
            for item in self.items.values():
                item.reload()
        binding = event.get("binding", {}).get("command", "").removeprefix("focus, ")
        if self.guide and (
            change in ("new", "close", "move", "floating", "reload", "fullscreen_mode")
            or ("current" in event and change == "focus")
            or (binding and not binding.startswith("nop atowm-"))
        ):
            self.guide.close()
        if binding.startswith("nop atowm-"):
            self.binding(binding[10:])
        elif change == "focus" and (current := event.get("current")) and "id" in current:
            self.desktops.focused(current["id"])
        elif "current" in event or change in ("reload", "unspecified"):
            self.desktops.refresh()
        elif change == "new" and "container" in event:
            self.mapped(event["container"])
        elif change == "exit":
            Gtk.main_quit()
        if change in ("new", "close") or event.get("first"):
            self.origins.changed()
        if change in ("close", "move", "empty", "new", "title") or event.get("first"):
            for job in self.closing.values():
                job.changed()

    def mapped(self, node: sway.Node, tree: sway.Node | None = None) -> None:
        pending = self.pending.pop(node.get("pid", -1), None)
        if not pending:
            return
        task, anchor, _ = pending
        root = sway.subtree(task, tree)
        if node["id"] not in {n["id"] for n in sway.windows(root)}:
            sway.command(
                f"[con_id={int(node['id'])}] move container to workspace {sway.workspace(task)}"
            )
        if anchor:
            sway.place_tab(root, anchor, node["id"])
        if layout := self.starting.pop(node["pid"], None):
            layout.mapped(node["id"])

    def controllers_changed(self) -> None:
        # A forked launch leaves no process to match with a window.
        held = [
            f" {sway.workspace(self.control.grants[token])} {host.pid}"
            for token in self.control.owners.values()
            if (host := self.hosts.get(token))
        ]
        try:
            sway.command("atowm_controllers" + "".join(held))
        except (OSError, ValueError) as error:
            # Stock Sway can still lend a lock. It just cannot hold the window.
            logging.warning("Could not update the controller windows: %s", error)

    def controller_stayed(self, window: sway.Node) -> None:
        for token in self.control.owners.values():
            host = self.hosts.get(token)
            if host and host.pid == window.get("pid"):
                self.held_notice = self.notifications.error(
                    "Cannot move the controlling window",
                    "Run atowmctl unlock in it first.",
                    self.held_notice,
                    transient=True,
                )

    @property
    def current(self) -> Task:
        return self.recent[0]

    def available(self, task: Task) -> bool:
        return task.status == "active" and task.id not in self.closing

    def previous(self) -> Task | None:
        return next((t for t in self.recent[1:] if self.available(t)), None)

    def home(self, preset: str) -> None:
        entries = self.presets.get(preset, {}).get("local", [])
        try:
            task = self.catalogue.new_home()
            if entries:
                task.command = local_command(self, entries[0])
            self.catalogue.add(task)
            Layout(self, task, entries).start()
        except (OSError, ValueError) as error:
            self.notifications.error("Could not create workspace", str(error))

    def adopt(self, desktop: sway.Node, home: Task | None) -> Task:
        task = home or self.catalogue.new_home()
        sway.adopt(desktop, task)
        if home is None:
            # The desktop already exists. Keep it usable if persistence fails.
            self.catalogue.tasks.insert(0, task)
            try:
                self.catalogue.save()
            except OSError as error:
                self.notifications.error("Could not save Home workspace", str(error))
        return task

    def sync(self, force: bool = False) -> None:
        self.desktops.sync(force)

    def apply_desktops(self, desktops: list[sway.Node], force: bool) -> bool:
        self.focused_monitor = outputs.focused(self.window.get_display(), desktops)
        tasks = {sway.workspace(t): t for t in self.catalogue.tasks}
        names = {w["name"] for w in desktops}
        homes = (t for name, t in tasks.items() if name not in names and self.available(t) and t.is_home)
        visible: dict[str, str] = {}
        remotes: dict[Gdk.Monitor, Target] = {}
        current = None
        for desktop in desktops:
            task = tasks.get(desktop["name"])
            if task is None:
                try:
                    task = self.adopt(desktop, next(homes, None))
                except (OSError, ValueError) as error:
                    self.notifications.error("Could not adopt desktop", str(error))
                    continue
                force = True
            if desktop["visible"]:
                visible[sway.workspace(task)] = desktop["output"]
                if remote := task.remote:
                    monitor = outputs.for_workspace(self.window.get_display(), desktop)
                    if monitor:
                        remotes[monitor] = remote
            if desktop["focused"]:
                current = task
        self.bars.workspaces(self.ssh.sync(remotes))
        focused = current is not None
        if current is None:
            # During output changes Sway may briefly report no keyboard focus.
            if not self.catalogue.tasks:
                self.catalogue.tasks.append(self.catalogue.new_home())
            current = (
                self.current
                if self.recent and self.current in self.catalogue.tasks
                else self.catalogue.tasks[0]
            )
        changed = not self.recent or current is not self.current
        if not force and not changed and visible == self.visible:
            return focused
        for output in sorted(visible.values()):
            self.monitors.register(output)
        # Only observed Sway focus changes count as visits. Drop closed tasks
        # here too, including ones closed in the background.
        self.recent = [current] + [
            t for t in self.recent if t is not current and sway.workspace(t) in tasks
        ]
        if changed:
            self.activate(current)
        self.visible = visible
        self.sidebar(changed=changed)
        return focused

    def binding(self, action: str) -> None:
        """Only queue shortcuts that need fresh focus or an earlier action."""
        if action in PRIVACY:
            # Preserve completed gestures even if their delivery is delayed.
            self.desktops.cancel_trailing(UNCOMMITTED)
            return self.desktops.dispatch(action)
        if not self.desktops.has_waiting_actions:
            if action in ("sidebar", "hide-notifications"):
                return self.desktops.dispatch(action)
            # Resolve a visible guide's input against its displayed targets.
            if self.guide and (
                action in BROWSE or action.isdigit() or action in ("guide-accept", "super-release")
            ):
                return self.desktops.dispatch(action)
            if action == "super-release":
                return
        self.desktops.when_focused(action)

    def action(self, action: str, monitor: Gdk.Monitor | None = None) -> None:
        if source := PRIVACY.get(action):
            if self.guide:
                self.guide.close()
            return self.system.controls[source].toggle()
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
        if step := WORKSPACE_STEPS.get(action):
            if not self.guide:
                self.action("workspaces")
            action = step
        if guide := self.guide:
            if action.isdigit():
                return guide.select(int(action))
            if action in GUIDE_STEPS:
                return guide.browse(guide.index + GUIDE_STEPS[action])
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
        if action in GUIDES:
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
            self.guide = Guide(self, action)
            return
        verb, _, preset = action.partition(" ")
        preset = preset.strip()
        if self.prompt:
            if isinstance(self.prompt, DIALOGS.get(action, ())):
                self.prompt.dismiss()
            elif verb == "new" and isinstance(self.prompt, Switcher):
                self.prompt.dismiss(after=lambda: self.create(preset))
        elif self.help:
            resume = lambda: self.desktops.attempt(lambda: self.action(action, monitor))
            self.help.dismiss(after=None if action == "help" else resume)
        elif action in DIALOGS:
            self.open_dialog(action, monitor)
        elif verb == "new":
            self.create(preset)
        elif action.isdigit():
            targets = self.workspaces()
            if 1 <= int(action) <= len(targets):
                self.open(targets[int(action) - 1])
        else:
            self.perform(action)

    def open_dialog(self, action: str, monitor: Gdk.Monitor | None) -> None:
        match action:
            case "take-action":
                access = self.codex_access
                if access is None:
                    raise ValueError("Take Action is off.")
                if self.current.remote:
                    raise ValueError("Open a local workspace to use Take Action.")
                reading = access.current
                if isinstance(reading, Ready):
                    self.prompt = TakeAction(self)
                    return
                if isinstance(reading, SignIn):
                    title, detail = reading.message, f"Run {reading.command}"
                elif isinstance(reading, Failed):
                    title, detail = reading.message, reading.detail
                else:
                    self.notifications.error(
                        "Take Action", "Still checking Codex sign-in. Try again shortly.", transient=True
                    )
                    return
                self.codex_notice = self.notifications.error(
                    title, detail, self.codex_notice, action=("Recheck", access.recheck)
                )
            case "apps":
                self.prompt = Launcher(self)
            case "clipboard":
                if not self.clipboard:
                    raise ValueError("Clipboard history is off.")
                self.prompt = ClipboardDialog(self, self.clipboard)
            case "controls":
                self.prompt = Controls(self, monitor)
            case "history":
                self.prompt = History(self)
            case "inbox":
                self.notifications.open(monitor=monitor)
            case "keyboard" if not self.environment.nested:
                self.prompt = KeyboardPicker(self)
            case "power":
                self.prompt = PowerMode(self, monitor)
            case "recover":
                self.recover(self.current)
            case "session" if self.system.session.busy:
                self.notifications.error(
                    "Power & session", "A request is already in progress.", transient=True
                )
            case "session" if not self.environment.nested:
                self.prompt = SessionMenu(self)
            case "switch":
                self.prompt = Switcher(self)

    def perform(self, action: str) -> None:
        match action:
            case "help":
                self.help = Help(self)
            case "back":
                if previous := self.previous():
                    self.open(previous)
            case "close-workspace":
                self.close_workspace(self.current, confirm=True)
            case "home":
                self.home(self.default_presets.get("local") or "")
            case "sidebar":
                self.toggle()
            case "close-tab":
                sway.close_tab()
            case "previous-tab" | "next-tab":
                tree = sway.query("get_tree")
                group = tabs(tree)
                step = 1 if action == "next-tab" else -1
                for index, target in enumerate(group):
                    if target.selected:
                        return select_tab(tree, group[(index + step) % len(group)])
            case "terminal" | "tab" | "horizontal" | "vertical":
                self.open_terminal(action)
            case _:
                raise ValueError(f"Unknown action “{action}”.")

    def open_terminal(self, position: str) -> None:
        task = self.current
        self.cancel_close(task)
        if task.id in self.closing:
            return
        anchor = None
        if position == "tab":
            anchor = sway.prepare_tab(sway.query("get_tree"))
        elif position in SPLITS:
            sway.command(SPLITS[position])
        self.spawn(task, terminal_command(task.project), anchor=anchor)

    def output(self, task: Task) -> str | None:
        return self.visible.get(sway.workspace(task))

    def workspaces(self, *, visible_first: bool = False) -> list[Task]:
        # Keep keyboard numbers stable. Only the switcher promotes visible
        # tasks within each section, matching the sidebar.
        def order(task: Task) -> tuple[int, bool]:
            return SECTIONS.index(task.section), visible_first and self.output(task) is None

        return sorted(self.catalogue.tasks, key=order)

    def location_changed(self) -> None:
        self.origins.changed()
        if isinstance(self.prompt, Recovery) or (
            isinstance(self.prompt, (Switcher, History)) and self.prompt.entry.get_text().strip()
        ):
            self.prompt.refresh()

    def watch_worktrees(self) -> None:
        folders = {task.cwd for task in self.catalogue.tasks if not task.remote}
        self.activity.worktrees.sync(folders | self.origins.folders)

    def sidebar(self, *, changed: bool = False) -> None:
        self.watch_worktrees()
        self.origins.renamed()
        if isinstance(self.prompt, Switcher):
            self.prompt.refresh()
        elif (
            isinstance(self.prompt, (ConfirmClose, Launcher))
            and self.prompt.task not in self.catalogue.tasks
        ):
            # A controller may finish shutdown while this dialog owns the keyboard.
            self.prompt.dismiss()

        groups: dict[str, dict[str, Task]] = {name: {} for name in self.sections}
        for task in self.catalogue.tasks:
            groups[task.section][sway.workspace(task)] = task
        animate = changed and enabled(self.catalogue)
        for name, section in self.sections.items():
            section.sync(self, groups[name], animate)

    def recover(self, task: Task) -> None:
        if self.prompt or task.id in self.closing:
            return
        if self.current is not task:
            self.open(task)
        if self.current is task:
            self.prompt = Recovery(self, task)

    def can_close(self, task: Task) -> bool:
        return any(t is not task and t.id not in self.closing for t in self.catalogue.tasks)

    def cancel_close(self, task: Task, *, unlocking: bool = False) -> None:
        job = self.closing.get(task.id)
        if isinstance(job, Cooperative) and not (unlocking and job.armed):
            job.release()

    def close_workspace(self, task: Task, *, confirm: bool = False) -> bool:
        if isinstance(self.closing.get(task.id), Closing) or task not in self.catalogue.tasks:
            return True
        # Check both before showing the dialog and on acceptance. Another
        # close may already have reserved the last remaining workspace.
        if not self.can_close(task):
            self.notifications.error("Cannot close the last workspace", self.keys.last_workspace())
            return False
        if confirm:
            self.prompt = ConfirmClose(self, task)
            return True
        if self.guide:
            self.guide.close()
        self.cancel_close(task)
        job = self.closing[task.id] = Closing(self, task)
        job.start()
        return True

    def replacement(self, task: Task) -> Task | None:
        """Only switch the focused output. Other desktops can be adopted in place."""
        desktops = sway.query("get_workspaces")
        active = next((w for w in desktops if w["focused"]), None)
        if not active or active["name"] != sway.workspace(task):
            return None
        elsewhere = {w["name"] for w in desktops if w["output"] != active["output"]}
        # Prefer a previous visit, then an unvisited workspace on this output.
        for t in self.recent + self.catalogue.tasks:
            if t is not task and self.available(t) and sway.workspace(t) not in elsewhere:
                return t
        return None

    def edit_workspace(self, task: Task, action: str) -> bool:
        """Show UI failures here. Controller requests receive the exception over IPC."""
        try:
            self.change(task, action)
        except (OSError, ValueError) as error:
            self.notifications.error("Could not update workspace", str(error))
            return False
        return True

    def change(self, task: Task, action: str, value: str = "") -> None:
        target = new_home = None
        if action == "snooze" and task is self.current:
            target = self.previous()
            if target is None:
                target = new_home = self.catalogue.new_home()
        if not self.catalogue.update_task(task, action, value, add=new_home):
            return
        if action == "attention":
            self.notifications.attention(task)
        elif action == "ack":
            self.notifications.acknowledge(task)
        if action == "wake":
            self.open(task)
        elif target:
            sway.switch(target)
            self.sync(force=True)
        else:
            self.sidebar()

    def activate(self, task: Task) -> None:
        if task.status == "active" and not task.attention:
            return
        try:
            self.catalogue.update_task(task, "activate")
        except OSError as error:
            self.notifications.error("Could not save workspace state", str(error))
            return
        self.notifications.acknowledge(task)

    def open(self, task: Task) -> None:
        """Focus an existing workspace, even if it has no windows or its directory is gone."""
        if task not in self.catalogue.tasks:
            return
        try:
            if task.id in self.closing and not sway.windows(sway.subtree(task)):
                return
            sway.switch(task)
            if self.current is task:
                self.activate(task)
            self.sync(force=True)
        except (OSError, ValueError) as error:
            self.notifications.error("Could not open workspace", str(error))

    def start(self, task: Task) -> None:
        """Run the initial command on explicit launch, independently of navigation."""
        self.open(task)
        if self.current is task and task.id not in self.closing:
            self.spawn(task, task.command)

    def launching(self, task: Task) -> bool:
        return any(t is task for t, _, _ in self.pending.values()) or any(
            p.task is task for p in self.placements
        )

    def cancel_placements(self, task: Task, token: str | None = None) -> None:
        for placement in self.placements:
            if placement.task is task and (token is None or placement.token == token):
                placement.cancel()

    def new_viewer(self, task: Task, desktop: str, name: str) -> tuple[list[str], RemoteSession]:
        if not task.remote:
            raise ValueError("A remote application requires an SSH workspace")
        window = RemoteSession(desktop, name, secrets.token_hex(16), task.remote)
        return ["atowm-viewer", "--", task.project, window.session, name, desktop], window

    def view_remote(self, task: Task, item: RemoteApp | RemoteSession) -> None:
        if task not in self.catalogue.tasks or not task.remote:
            return
        if isinstance(item, RemoteApp):
            argv, window = self.new_viewer(task, item.desktop, item.name)
        else:
            # Recovery must never launch a replacement if the original session ended.
            if item.target != task.remote:
                return
            window = item
            argv = ["atowm-viewer", "--", task.project, item.session, item.name]
        self.spawn(task, argv, viewer=window)

    def spawn(
        self,
        task: Task,
        argv: list[str],
        *,
        anchor: int | None = None,
        cwd: str | None = None,
        placement: Placement | None = None,
        viewer: RemoteSession | None = None,
        take_action: bool = False,
    ) -> int | None:
        if task.id in self.closing:
            return None
        # Two viewers would compete to set the size of one remote display.
        remote = task.remote
        if viewer and viewer.session in self.viewers:
            return None
        cwd = cwd or task.cwd
        variables = self.control.grant(task, take_action=take_action)
        try:
            env = {**self.environment.applications, **variables, "PWD": cwd}
            if remote:
                env.update(remote.environment())
            process = (
                placement.spawn(argv, env)
                if placement
                else subprocess.Popen(argv, cwd=cwd, start_new_session=True, env=env)
            )
        except (OSError, ValueError) as e:
            self.control.ended(task, variables["ATOWM_TOKEN"])
            if placement:
                placement.channel.close()
                raise
            self.notifications.error("Could not launch application", str(e))
            return
        token = variables["ATOWM_TOKEN"]
        if not placement or not placement.fork:
            self.hosts[token] = process
        if viewer:
            self.viewers[viewer.session] = (viewer, process)
        if placement:
            self.placements.add(placement)
        else:
            self.pending[process.pid] = (task, anchor, process)

        def finished() -> None:
            if viewer:
                del self.viewers[viewer.session]
            if not placement:
                self.pending.pop(process.pid, None)
                if self.starting.pop(process.pid, None) and self.available(task):
                    self.notifications.error("Application exited before opening a window", task.title)
                if job := self.closing.get(task.id):
                    job.changed()
            # Exit hooks can release the lock before the terminal is reaped.
            job = self.closing.get(task.id)
            if isinstance(job, Cooperative) and job.host is process:
                job.release(exited=True)
            self.hosts.pop(token, None)
            self.control.ended(task, token)

        def placed() -> None:
            if placement:
                self.placements.discard(placement)
                if job := self.closing.get(task.id):
                    job.changed()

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

    def window_request(self, task: Task, req: Request) -> object:
        op = req["op"]
        if op == "close":
            return coordinate(self, task, req)
        if op in ("tree", "windows"):
            return sway.subtree(task)
        if (op in EDITS or op in ("tab", "split")) and task.id in self.closing:
            raise ValueError("Workspace is closing")
        if op in EDITS or op in GESTURES or op in ("wm", "capture"):
            job = self.closing.get(task.id)
            if op == "wm" and req["action"] == "kill" and isinstance(job, Cooperative):
                job.request(req["window"])
                return None
            return native.operate(task, req)
        if op not in ("tab", "split"):
            raise ValueError("Unknown window operation")
        if "anchor" in req:
            placement = Placement(task, req, self.environment.runtime)
            self.spawn(task, req["command"], placement=placement)
            return placement.result
        tree = sway.query("get_tree")
        if not sway.focus_path(sway.subtree(task, tree)):
            raise ValueError("Focus this workspace before opening native windows")
        if op == "split":
            sway.command(SPLITS[req["axis"]])
        return self.spawn(task, req["command"], anchor=sway.prepare_tab(tree) if op == "tab" else None)

    def shutdown(self) -> None:
        if self.desktop_events:
            self.desktop_events.close()
        for placement in self.placements:
            placement.cancel()
        if self.guide:
            self.guide.close()
        for job in self.closing.values():
            job.stop()
        self.window.get_screen().disconnect(self.monitor_signal)
        # Retire GTK callbacks on the main thread while their owners are alive.
        for overlay in (self.prompt, self.form, self.help):
            if overlay:
                overlay.window.destroy()
        self.window.destroy()
        self.system.stop()
        if self.codex_access:
            self.codex_access.stop()
        if self.clipboard:
            self.clipboard.stop()
        self.notifications.stop()
        self.local_apps.stop()
        self.ssh.stop()
        self.bars.stop()
        for item in self.items.values():
            item.stop()
        self.activity.stop()
        self.events.close()
        self.origins.stop()
        self.desktops.stop()
        self.control.close()
        self.pool.shutdown(wait=True)


def run(config: Path | None, environment: Environment) -> None:
    settings = Settings.load(config, nested=environment.nested)
    sway.use(environment.compositor)
    load_theme()
    with (
        (environment.runtime / "atowm.lock").open("w") as lock,
        tempfile.TemporaryDirectory(dir=environment.runtime, prefix="at-") as tmp,
    ):
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        shell = Shell(Path(tmp), environment, settings)

        def quit_session() -> bool:
            Gtk.main_quit()
            return False

        for sig in (signal.SIGTERM, signal.SIGINT):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, quit_session)
        try:
            Gtk.main()
        finally:
            shell.shutdown()
