"""The user service that exposes hardware cameras to PipeWire."""

from collections.abc import Callable
from pathlib import Path

from atowm.status.dbus import Watch
from atowm.status.process import run
from atowm.ui.bindings import Gio, GLib

SERVICE = "atowm-camera.service"


def camera(state: Path, enable: bool | None = None) -> bool | None:
    """Only a missing unit is confirmed absent. Propagate transport and read errors."""
    if enable is not None:
        # systemd also checks this on login and PipeWire restarts.
        disabled = state / "camera-disabled"
        if enable:
            disabled.unlink(missing_ok=True)
        else:
            disabled.parent.mkdir(parents=True, exist_ok=True)
            disabled.touch()
        run("systemctl", "--user", "start" if enable else "stop", SERVICE)
    fields = run(
        "systemctl", "--user", "show", SERVICE, "-p", "LoadState", "-p", "ActiveState"
    ).splitlines()
    if "LoadState=loaded" in fields:
        if "ActiveState=active" in fields:
            return True
        if "ActiveState=inactive" in fields:
            return False
        if "ActiveState=failed" in fields:
            raise ValueError("Camera service failed")
    if "LoadState=not-found" in fields:
        return None
    raise ValueError("Camera service state unknown")


SYSTEMD = "org.freedesktop.systemd1"
MANAGER = "/org/freedesktop/systemd1"


class CameraWatch(Watch):
    """systemd only sends unit changes while a client has subscribed."""

    def __init__(self, changed: Callable[[], None]) -> None:
        super().__init__(
            SYSTEMD,
            changed,
            self.unit_changed,
            Gio.BusType.SESSION,
            path=MANAGER + "/unit/atowm_2dcamera_2eservice",
            properties=(SYSTEMD + ".Unit",),
        )

    def unit_changed(self, interface: str, member: str, args: GLib.Variant) -> None:
        _, changed, invalidated = args.unpack()
        if {"ActiveState", "LoadState"} & set(changed).union(invalidated):
            self.changed()

    def appeared(self, bus: Gio.DBusConnection, name: str, owner: str) -> None:
        super().appeared(bus, name, owner)
        bus.call(
            owner,
            MANAGER,
            SYSTEMD + ".Manager",
            "Subscribe",
            None,
            None,
            Gio.DBusCallFlags.NO_AUTO_START,
            2000,
            None,
            None,
        )

    def stop(self) -> None:
        if self.connection:
            self.connection.call(
                self.owner,
                MANAGER,
                SYSTEMD + ".Manager",
                "Unsubscribe",
                None,
                None,
                Gio.DBusCallFlags.NO_AUTO_START,
                2000,
                None,
                None,
            )
        super().stop()
