"""Exercise real WirePlumber routing deltas on a private PipeWire graph."""

import os
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from atowm.reading import Absent, Failed, Ready
from atowm.status.capture import Source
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
    model = SystemState(lambda title, detail: errors.append(detail), battery=False, resumed=lambda: None)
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
        assert not errors, errors
    finally:
        model.stop()
    print("Live PipeWire microphone hotplug, mute, removal and rediscovery passed")


with tempfile.TemporaryDirectory() as runtime:
    os.environ["PIPEWIRE_RUNTIME_DIR"] = runtime
    with service("pipewire"):
        wait((Path(runtime) / "pipewire-0").is_socket, "PipeWire did not start")
        with service("wireplumber"):
            exercise()
