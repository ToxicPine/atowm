"""Control the default microphone and WirePlumber's hardware camera profile."""

import os
import re
import subprocess
from pathlib import Path

from atowm.status.capture import Source

MIC = "@DEFAULT_AUDIO_SOURCE@"
CAMERA = "atowm-camera.service"


def run(*args: str) -> str:
    return subprocess.check_output(
        args, text=True, stderr=subprocess.DEVNULL, timeout=3, env={**os.environ, "LC_ALL": "C"}
    ).strip()


def device_state(source: Source, enable: bool | None = None) -> bool | None:
    """Read back the effective state after any change. None means no control."""
    try:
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
                if "ActiveState=inactive" in fields or "ActiveState=failed" in fields:
                    return False
    except (OSError, subprocess.SubprocessError):
        # Services may be restarting, or the default input may have disappeared.
        pass
    return None
