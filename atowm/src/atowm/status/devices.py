"""Control the default microphone and WirePlumber's hardware camera profile."""

import os
import re
import subprocess
from collections.abc import Callable
from pathlib import Path

from atowm.status.capture import Source
from atowm.status.dbus import Watch
from atowm.ui.bindings import Gio, GLib

MIC = "@DEFAULT_AUDIO_SOURCE@"
CAMERA = "atowm-camera.service"


def run(*args: str) -> str:
    return subprocess.check_output(
        args, text=True, stderr=subprocess.DEVNULL, timeout=3, env={**os.environ, "LC_ALL": "C"}
    ).strip()


def device_state(source: Source, enable: bool | None = None) -> bool | None:
    """Only a missing unit is confirmed absent. Propagate transport and read errors."""
    if source == Source.MIC:
        if enable is not None:
            run("wpctl", "set-mute", MIC, "0" if enable else "1")
        volume = run("wpctl", "get-volume", MIC)
        if re.fullmatch(r"Volume: [0-9]+(?:\.[0-9]+)?( \[MUTED\])?", volume):
            return not volume.endswith("[MUTED]")
    elif source == Source.CAMERA:
        if enable is not None:
            # systemd also checks this on login and PipeWire restarts.
            state_dir = Path(os.getenv("XDG_STATE_HOME", Path.home() / ".local/state"))
            disabled = state_dir / "atowm/camera-disabled"
            if enable:
                disabled.unlink(missing_ok=True)
            else:
                disabled.parent.mkdir(parents=True, exist_ok=True)
                disabled.touch()
            run("systemctl", "--user", "start" if enable else "stop", CAMERA)
        state = run("systemctl", "--user", "show", CAMERA, "-p", "LoadState", "-p", "ActiveState")
        fields = state.splitlines()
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
    raise ValueError("Microphone state unknown")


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
