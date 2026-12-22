"""Live output inventories, physical device lifetimes and safe audio routing."""

from __future__ import annotations

import subprocess
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace

from atowm.reading import Checking, Failed, Reading, Ready, Unavailable
from atowm.status import displays
from atowm.status.capture import PipeWire, Sink
from atowm.status.device import Device, Level, Report, error_detail

if sys.platform == "darwin":
    from atowm.status import macos as audio
else:
    from atowm.status import audio

type Target = Sink | displays.Display


@dataclass(frozen=True)
class Inventory:
    targets: tuple[Target, ...]
    default: Sink | None = None
    outputs: tuple[displays.Output, ...] = ()
    issue: str = ""

    def local(self, origin: tuple[int, int] | None) -> displays.Display | None:
        return next((o.display for o in self.outputs if o.origin == origin), None)


class LevelDevice(Device[Level]):
    def __init__(self, group: Targets, target: Target) -> None:
        self.group, self.target = group, target
        self.blocked = ""
        self.retry_delay = 0
        self.next_probe = 0.0
        name = "volume" if isinstance(target, Sink) else "brightness"
        super().__init__(
            group.ddc
            if group.ddc and isinstance(target, displays.Display) and target.bus
            else group.pool,
            group.report,
            f"{name} on {target.name}",
            self.level,
            absent="No brightness control",
        )

    def publish(self, reading: Reading[Level]) -> None:
        if self.blocked:
            # A probe started before the output went away cannot re-enable it.
            reading = Failed(self.blocked)
        elif isinstance(reading, Failed):
            self.retry_delay = min(900, max(60, self.retry_delay * 2))
            self.next_probe = time.monotonic() + self.retry_delay
        else:
            self.retry_delay = 0
            self.next_probe = 0
        super().publish(reading)

    def adjust(self, percent: int) -> None:
        if not isinstance(self.current, Unavailable):
            self.submit(lambda: self.level(percent), replace(self.current.value, percent=percent))

    def toggle_mute(self) -> None:
        if isinstance(self.target, Sink) and not isinstance(self.current, Unavailable):
            muted = not self.current.value.muted
            self.submit(
                lambda: self.level(muted=muted), replace(self.current.value, muted=muted), key="mute"
            )

    def level(self, percent: int | None = None, *, muted: bool | None = None) -> Level | None:
        target = self.target
        if self.stopped:
            raise ValueError("Device disconnected")
        if isinstance(target, Sink):
            self.group.check_sink(target)
            return audio.volume(target, percent, muted=muted)
        if self.blocked:
            raise ValueError(self.blocked)
        if not target.connector:
            raise ValueError("Cannot identify display")
        if not target.backlight and not target.bus:
            return None
        if target.bus and percent is not None and not isinstance(self.confirmed, Unavailable):
            return displays.brightness(target, percent, maximum=self.confirmed.value.maximum)
        return displays.brightness(target, percent)


class Targets(Device[Inventory]):
    """Reconcile queues before publishing the inventory to any views."""

    def __init__(
        self, pool: ThreadPoolExecutor, report: Report, monitor: PipeWire | None = None
    ) -> None:
        self.monitor = monitor
        self.ddc = None if monitor else ThreadPoolExecutor(max_workers=1, thread_name_prefix="ddc")
        self.levels: dict[Target, LevelDevice] = {}
        self.deferred: Sink | None = None
        super().__init__(
            pool,
            report,
            "sound output" if monitor else "display",
            self.discover,
            absent="No sound outputs" if monitor else "No displays",
        )
        self.subscribe(self.reconcile)

    def discover(self) -> Inventory | None:
        if self.monitor is None:
            outputs = displays.discover()
            return Inventory(tuple(o.display for o in outputs), outputs=outputs) if outputs else None
        sinks = self.monitor.sinks
        if sinks is None:
            raise ValueError("PipeWire unavailable")
        if not sinks:
            return None
        try:
            ident = audio.default_sink()
        except (OSError, subprocess.SubprocessError, ValueError) as error:
            return Inventory(sinks, issue=error_detail(error))
        default = next((s for s in sinks if s.ident == ident), None)
        return Inventory(sinks, default, issue="" if default else "No default output")

    def publish(self, reading: Reading[Inventory]) -> None:
        if not isinstance(reading, Unavailable) and any(o.issue for o in reading.value.outputs):
            # Preserve the existing queue during a transient identity failure.
            # Its controls remain blocked until we verify the connector again.
            known = {t.output: t for t in self.levels if isinstance(t, displays.Display)}
            outputs = tuple(
                replace(o, display=known[o.display.output])
                if o.issue and o.display.output in known
                else o
                for o in reading.value.outputs
            )
            inventory = replace(
                reading.value, targets=tuple(o.display for o in outputs), outputs=outputs
            )
            reading = replace(reading, value=inventory)
        if (
            self.deferred
            and not isinstance(reading, Unavailable)
            and self.deferred in reading.value.targets
        ):
            reading = Ready(replace(reading.value, default=self.deferred), pending=True)
        super().publish(reading)

    def reconcile(self, reading: Reading[Inventory]) -> None:
        # A failed lookup cannot establish removal. Keep the queues until
        # enumeration succeeds, while the views disable the old rows.
        if isinstance(reading, Failed):
            return
        targets = reading.value.targets if not isinstance(reading, Unavailable) else ()
        for target in self.levels.keys() - set(targets):
            if target == self.deferred:
                self.deferred = None
            self.levels.pop(target).stop(disconnected=True)
        if isinstance(reading, Unavailable):
            return
        blocked: dict[Target, str] = {
            o.display: o.issue or "Display asleep"
            for o in reading.value.outputs
            if o.issue or not o.powered
        }
        for target in targets:
            reason = blocked.get(target, "")
            device = self.levels.get(target)
            if device is None:
                device = self.levels[target] = LevelDevice(self, target)
            elif device.blocked == reason:
                continue
            device.blocked = reason
            if reason:
                device.publish(Failed(reason))
            else:
                device.refresh()

    def subscribe_default_level(self, listener: Callable[[Reading[Level]], None]) -> Callable[[], None]:
        """Follow the confirmed route and level, including while a chooser is optimistic."""
        detach_level: Callable[[], None] | None = None

        def follow(_: Reading[Inventory]) -> None:
            nonlocal detach_level
            if detach_level:
                detach_level()
                detach_level = None
            inventory = self.confirmed
            if isinstance(inventory, Unavailable):
                listener(inventory)
                return
            default = inventory.value.default
            if default is None:
                # An empty graph is Absent above. A graph with sinks but no
                # resolved route cannot establish the default output's level.
                listener(Failed(inventory.value.issue or "No default output"))
            elif (device := self.levels.get(default)) is None:
                listener(Checking())
            else:
                detach_level = device.subscribe(lambda _: listener(device.confirmed))

        detach_inventory = self.subscribe(follow)

        def stop() -> None:
            detach_inventory()
            if detach_level:
                detach_level()

        return stop

    def check_sink(self, target: Sink) -> tuple[Sink, ...]:
        sinks = self.monitor.sinks if self.monitor else None
        if not sinks or target not in sinks:
            raise ValueError("Output disconnected")
        return sinks

    def choose(self, target: Sink) -> None:
        if self.deferred:
            self.levels[self.deferred].after_write = None
            self.deferred = None
        device = self.levels[target]
        if device.writing:
            # A failed headphone adjustment must never route sound to a louder
            # device, even when the chooser has been closed in the meantime.
            self.deferred = target
            device.after_write = self.route_after_level
            self.publish(self.current)
        else:
            self.route(target)

    def route_after_level(self, success: bool) -> None:
        target, self.deferred = self.deferred, None
        if target and success:
            self.route(target)
        else:
            self.publish(self.confirmed)
            self.refresh()

    def route(self, target: Sink) -> None:
        def select() -> Inventory:
            self.check_sink(target)
            audio.select_sink(target)
            return Inventory(self.check_sink(target), target)

        if not isinstance(self.current, Unavailable):
            self.submit(select, replace(self.current.value, default=target, issue=""))
        else:
            self.report("Could not change sound output", self.current.message)

    def stop(self, *, disconnected: bool = False) -> None:
        for level in self.levels.values():
            level.stop()
        super().stop(disconnected=disconnected)
        if self.ddc:
            self.ddc.shutdown(wait=False, cancel_futures=True)
