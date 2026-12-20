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
        self.offline = Status("Offline", "Skydive  ·  Run waterfall serve to start the provider")
        self.status = self.offline
        self.watch = Gio.bus_watch_name(
            Gio.BusType.SESSION, NAME, Gio.BusNameWatcherFlags.NONE, self.appeared, self.vanished
        )

    def appeared(self, connection: Gio.DBusConnection, _: str, owner: str) -> None:
        actions = self.actions = Gio.DBusActionGroup.get(connection, owner, PATH)
        actions.connect("action-added::status", self.refresh)
        actions.connect("action-state-changed::status", self.refresh)
        actions.connect("action-removed::status", self.refresh)
        self.refresh(actions)

    def refresh(self, actions: Gio.DBusActionGroup, *_: object) -> None:
        if actions is not self.actions:
            return
        state = actions.get_action_state("status")
        if state is None or state.get_type_string() != "(sb)":
            self.publish(Status("Unavailable", "Skydive  ·  No session status", "warning"))
            return
        phase, attached = state.unpack()
        label, tone = PHASES.get(phase, PHASES["unavailable"])
        sharing = phase == "sharing"
        detail = "Screen sharing with control" if sharing else label
        if attached:
            detail += "  ·  RPC client attached"
        self.publish(
            Status(
                label,
                f"Skydive  ·  {detail}\nPreferences  ·  Super+Shift+,"
                "\nToggle  ·  Super+Shift+G    Force stop  ·  Super+Shift+X",
                tone,
                frozenset([Source.SCREEN]) if sharing else frozenset(),
            )
        )

    def vanished(self, _: Gio.DBusConnection | None, name: str) -> None:
        self.actions = None
        self.publish(self.offline)

    def activate(self) -> None:
        if self.actions:
            self.actions.activate_action("settings", None)

    def stop(self) -> None:
        Gio.bus_unwatch_name(self.watch)
        self.actions = None
