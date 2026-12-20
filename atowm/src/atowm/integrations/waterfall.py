"""One session-bus subscription for all outputs. No RPC grants are needed."""

from __future__ import annotations

from collections.abc import Callable

from atowm.status.capture import Source
from atowm.status.item import Status, StatusItem, Tone
from atowm.ui.bindings import Gio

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
        ("Super+Shift+K", "Send a prompt"),
        ("Super+Shift+M", "Toggle microphone"),
        ("Super+Shift+,", "Waterfall preferences"),
    ),
)


class Waterfall(StatusItem):
    shortcuts = SHORTCUTS

    def __init__(self, changed: Callable[[], None]) -> None:
        super().__init__(changed)
        self.actions: Gio.DBusActionGroup | None = None
        self.action: str | None = None
        self.offline = Status("Offline", "Skydive  ·  Run waterfall serve to start the provider")
        self.status = self.offline
        self.watch = Gio.bus_watch_name(
            Gio.BusType.SESSION, NAME, Gio.BusNameWatcherFlags.NONE, self.appeared, self.vanished
        )

    def appeared(self, connection: Gio.DBusConnection, _: str, owner: str) -> None:
        actions = self.actions = Gio.DBusActionGroup.get(connection, owner, PATH)
        actions.connect("action-added", self.refresh)
        actions.connect("action-enabled-changed", self.refresh)
        actions.connect("action-state-changed::status", self.refresh)
        actions.connect("action-removed", self.refresh)
        self.refresh(actions)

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
        self.publish(
            Status(
                label,
                f"Skydive  ·  {detail}\nPreferences  ·  Super+Shift+,"
                "\nToggle  ·  Super+Shift+G    Force stop  ·  Super+Shift+X",
                tone,
                frozenset([Source.SCREEN]) if sharing else frozenset(),
                enabled=self.action is not None,
            )
        )

    def vanished(self, _: Gio.DBusConnection | None, name: str) -> None:
        self.actions = None
        self.publish(self.offline)

    def activate(self) -> None:
        if self.actions and self.action:
            self.actions.activate_action(self.action, None)

    def stop(self) -> None:
        Gio.bus_unwatch_name(self.watch)
        self.actions = None
