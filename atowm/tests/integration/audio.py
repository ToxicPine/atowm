"""Exercise real WirePlumber routing deltas on a private PipeWire graph."""

import os
import subprocess
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from atowm.environment import Environment
from atowm.reading import Absent, Failed, Ready
from atowm.status.capture import Source
from atowm.status.device import Level
from atowm.status.state import SystemState
from atowm.ui.bindings import GLib


@contextmanager
def service(*command: str) -> Iterator[None]:
    with subprocess.Popen(command) as process:
        try:
            yield
        finally:
            process.terminate()


def wait(condition: Callable[[], bool], message: str) -> None:
    context = GLib.MainContext.default()
    deadline = time.monotonic() + 7
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        if condition():
            return
        time.sleep(0.01)
    raise AssertionError(message)


def exercise() -> None:
    errors: list[str] = []
    model = SystemState(
        lambda title, detail: errors.append(detail),
        environment,
        battery=False,
        tray=False,
        resumed=lambda: None,
    )
    mic = model.controls[Source.MIC]
    try:
        wait(lambda: isinstance(mic.current, Absent), "Empty graph did not establish absence")
        for _ in range(2):
            # The node belongs to pw-cli and disappears when the client exits.
            with service(
                "pw-cli",
                "-m",
                "create-node",
                "adapter",
                "{ factory.name=support.null-audio-sink node.name=test-mic "
                "media.class=Audio/Source/Virtual audio.position=[ FL FR ] }",
            ):
                wait(lambda: mic.current == Ready(True), "Virtual microphone did not appear")
                mic.toggle()
                wait(lambda: mic.current == Ready(False), "Mute did not settle")
                mic.toggle()
                wait(lambda: mic.current == Ready(True), "Unmute did not settle")
            wait(lambda: isinstance(mic.current, Absent), "Stale default after removing the last input")
            assert not isinstance(model.capture.current, Failed)
        with service(
            "pw-cli",
            "-m",
            "create-node",
            "adapter",
            "{ factory.name=support.null-audio-sink node.name=test-speaker "
            "media.class=Audio/Sink audio.position=[ FL FR ] }",
        ):
            wait(lambda: len(model.audio.levels) == 1, "Virtual output did not appear")
            (speaker,) = model.audio.levels.values()
            wait(lambda: isinstance(speaker.current, Ready), "Output level unavailable")
            speaker.toggle_mute()
            speaker.adjust(37)
            wait(lambda: speaker.current == Ready(Level(37, True)), "Changing volume lost mute")
            speaker.toggle_mute()
            wait(lambda: speaker.current == Ready(Level(37)), "Unmute changed the volume")
        wait(lambda: not model.audio.levels, "Removed output still accepts writes")
        assert not errors, errors
    finally:
        model.stop()
    print("Live PipeWire hotplug, microphone, volume and mute passed")


# There is no compositor here, so the displays stay unavailable.
runtime = Path(os.environ["XDG_RUNTIME_DIR"])
environment = Environment({}, runtime, runtime / "state", "")
with service("pipewire"):
    wait((runtime / "pipewire-0").is_socket, "PipeWire did not start")
    with service("wireplumber"):
        exercise()
