"""One session-bus subscription for all outputs. No RPC grants are needed."""

from __future__ import annotations

import logging
from collections.abc import Callable
from math import pi, tau

import cairo

from atowm.session import sway
from atowm.status.capture import Source
from atowm.status.item import Shortcuts, Status, StatusItem, Tone
from atowm.ui.bindings import Gio, Gtk

NAME = "io.github.ToxicPine.Waterfall"
PATH = "/io/github/ToxicPine/Waterfall"

# Display copy and color are local. Never render arbitrary bus text as markup.
PHASES: dict[str, tuple[str, Tone]] = {
    "checking": ("Checking", "muted"),
    "signed-out": ("Login", "muted"),
    "idle": ("Idle", "muted"),
    "listening": ("Listening", "pending"),
    "connecting": ("Connecting", "pending"),
    "sharing": ("Skydiving", "live"),
    "stopping": ("Stopping", "pending"),
    "blocked": ("Blocked", "warning"),
    "unavailable": ("Unavailable", "warning"),
}


# Directional actions stay safe if another monitor acts on the same snapshot.
ACTIONS = {
    "idle": ("start", "Start sharing with control"),
    "listening": ("start", "Start sharing with control"),
    "sharing": ("disconnect", "Stop sharing"),
    "signed-out": ("signin", "Sign In with ChatGPT"),
    "blocked": ("settings", "Open preferences"),
    "unavailable": ("settings", "Open preferences"),
}

SHORTCUTS = (
    "Skydive",
    (
        ("Super+Shift+G", "Start / stop sharing"),
        ("Super+Shift+X", "Force stop"),
        ("Super+Shift+M", "Toggle microphone"),
        ("Super+Shift+,", "Waterfall preferences"),
    ),
)


# Only these local constants may enter a Sway command. An empty or unknown
# accelerator releases the key, so other applications can use it normally.
PROMPT_KEYS = {
    "<Super><Shift>k": ("Mod4+Shift+k", "Super+Shift+K"),
    "<Super><Shift>Return": ("Mod4+Shift+Return", "Super+Shift+Return"),
    "<Control><Alt>k": ("Ctrl+Mod1+k", "Ctrl+Alt+K"),
}


def draw_muted_mic(widget: Gtk.DrawingArea, cr: cairo.Context) -> None:
    # The theme's symbolic icon dims only the mic. Paint both parts in one stroke.
    color = widget.get_style_context().get_color(widget.get_state_flags())
    cr.set_source_rgba(color.red, color.green, color.blue, color.alpha)
    cr.set_line_cap(cairo.LineCap.ROUND)
    cr.set_line_width(1.7)
    cr.arc(6, 3.5, 2, pi, tau)
    cr.arc(6, 7, 2, 0, pi)
    cr.close_path()
    cr.move_to(10.75, 6.5)
    cr.arc(6, 7, 4.75, 0, 0.06 * pi)
    cr.move_to(8, 11.3)
    cr.arc(6, 7, 4.75, 0.36 * pi, pi)
    cr.line_to(1.25, 6.5)
    cr.move_to(6, 11.75)
    cr.line_to(6, 14.5)
    cr.move_to(10.5, 10)
    cr.line_to(14.5, 14)
    cr.move_to(14.5, 10)
    cr.line_to(10.5, 14)
    cr.stroke()


class Waterfall(StatusItem):
    shortcuts: Shortcuts = SHORTCUTS

    def __init__(self, changed: Callable[[], None]) -> None:
        super().__init__(changed)
        self.actions: Gio.DBusActionGroup | None = None
        self.action: str | None = None
        self.offline = Status("Offline", "Skydive  ·  Run waterfall serve to start the provider")
        self.status = self.offline
        self.binding: str | None = None
        self.watch = Gio.bus_watch_name(
            Gio.BusType.SESSION, NAME, Gio.BusNameWatcherFlags.NONE, self.appeared, self.vanished
        )

    def appeared(self, connection: Gio.DBusConnection, _: str, owner: str) -> None:
        actions = self.actions = Gio.DBusActionGroup.get(connection, owner, PATH)
        actions.connect("action-added", self.refresh)
        actions.connect("action-enabled-changed", self.refresh)
        actions.connect("action-state-changed::status", self.refresh)
        actions.connect("action-state-changed::mic", self.refresh)
        actions.connect("action-removed", self.refresh)
        self.refresh(actions)
        actions.connect("action-added::command-shortcut", self.shortcut_changed)
        actions.connect("action-state-changed::command-shortcut", self.shortcut_changed)
        actions.connect("action-removed::command-shortcut", self.shortcut_changed)
        self.shortcut_changed(actions)

    def shortcut_changed(self, actions: Gio.DBusActionGroup, *_: object) -> None:
        if actions is self.actions:
            state = actions.get_action_state("command-shortcut")
            self.bind_prompt(state.unpack() if state and state.get_type_string() == "s" else "")

    def bind_prompt(self, accelerator: str) -> None:
        binding, label = PROMPT_KEYS.get(accelerator, (None, ""))
        if self.binding == binding:
            return
        if self.binding:
            try:
                sway.command(f"unbindsym --no-repeat {self.binding}")
            except (OSError, ValueError) as error:
                logging.warning("Cannot remove Waterfall shortcut: %s", error)
            self.binding = None
            self.shortcuts = SHORTCUTS
        if binding:
            try:
                sway.command(f"bindsym --no-repeat {binding} exec waterfall command")
            except (OSError, ValueError) as error:
                logging.warning("Cannot bind Waterfall shortcut: %s", error)
                return
            self.binding = binding
            self.shortcuts = (SHORTCUTS[0], (*SHORTCUTS[1], (label, "Send a prompt")))

    def reload(self) -> None:
        # Sway discarded runtime bindings along with its old configuration.
        self.binding = None
        self.shortcuts = SHORTCUTS
        if self.actions:
            self.shortcut_changed(self.actions)

    def refresh(self, actions: Gio.DBusActionGroup, *_: object) -> None:
        if actions is not self.actions:
            return
        self.action = None
        state = actions.get_action_state("status")
        if state is None or state.get_type_string() != "(sb)":
            self.publish(Status("Unavailable", "Skydive  ·  No session status", "warning"))
            return
        phase, attached = state.unpack()
        label, tone = PHASES.get(phase, PHASES["unavailable"])
        sharing = phase == "sharing"
        detail = label
        if phase in ACTIONS:
            action, hint = ACTIONS[phase]
            if actions.get_action_enabled(action):
                self.action = action
                detail = hint
            elif phase == "signed-out" and actions.get_action_enabled("settings"):
                # Return to a pending device code or an older provider.
                self.action = "settings"
                detail = "Open Waterfall sign-in"
        if attached:
            detail += "  ·  RPC client attached"
        mic = None
        if sharing:
            state = actions.get_action_state("mic")
            mic = state.unpack() if state is not None and state.get_type_string() == "s" else None
            if mic in ("muted", "unmuted", "disabled"):
                detail += f"\nSkydive microphone  ·  {mic.capitalize()}"
        self.publish(
            Status(
                label,
                f"Skydive  ·  {detail}\nPreferences  ·  Super+Shift+,"
                "\nToggle  ·  Super+Shift+G    Force stop  ·  Super+Shift+X",
                tone,
                frozenset([Source.SCREEN]) if sharing else frozenset(),
                enabled=self.action is not None,
                draw_icon=draw_muted_mic if mic == "muted" else None,
            )
        )

    def vanished(self, _: Gio.DBusConnection | None, name: str) -> None:
        self.bind_prompt("")
        self.actions = None
        self.publish(self.offline)

    def activate(self) -> None:
        if self.actions and self.action:
            self.actions.activate_action(self.action, None)

    def stop(self) -> None:
        Gio.bus_unwatch_name(self.watch)
        self.bind_prompt("")
        self.actions = None
