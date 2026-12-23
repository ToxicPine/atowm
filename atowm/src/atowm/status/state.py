"""Session state. Signals invalidate bounded worker reads, views only observe."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial

from atowm.environment import Environment
from atowm.reading import Failed, Observable, Reading, Ready, State
from atowm.status import audio, dbus, displays, keyboard, login, macos, network, power, radios
from atowm.status.battery import BatteryMonitor
from atowm.status.camera import CameraWatch, camera
from atowm.status.capture import PipeWire, Snapshot, Source, capture_activity, direct_recorder
from atowm.status.device import Device, Report
from atowm.status.indicators import CaptureControl
from atowm.status.item import StatusItem
from atowm.status.radios import Radio
from atowm.status.targets import Targets
from atowm.ui.bindings import GLib

DARWIN = sys.platform == "darwin"
OBJECTS = "org.freedesktop.DBus.ObjectManager"
HOTPLUG = ((OBJECTS, "InterfacesAdded"), (OBJECTS, "InterfacesRemoved"))


class SystemState:
    def __init__(
        self,
        report: Report,
        environment: Environment,
        *,
        battery: bool,
        resumed: Callable[[], None],
        items: tuple[StatusItem, ...] = (),
    ) -> None:
        self.resumed = resumed
        # Slow DDC and service timeouts cannot occupy the shell's action pool.
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="status")
        self.stopped = False
        self.battery: macos.BatteryState | BatteryMonitor | None = (
            (macos.BatteryState() if DARWIN else BatteryMonitor()) if battery else None
        )
        self.capture = State[frozenset[Source]]()
        microphone = macos.microphone if DARWIN else audio.microphone
        switch = macos.camera if DARWIN else partial(camera, environment.state)
        self.controls = {
            Source.MIC: CaptureControl(Source.MIC, self.pool, report, microphone),
            Source.CAMERA: CaptureControl(Source.CAMERA, self.pool, report, switch),
        }
        # macOS has no recorders that speak only Wayland protocols.
        recording = (lambda: False) if DARWIN else direct_recorder
        self.recorder = Device[bool](self.pool, report, "screen recorder", recording)

        def activity() -> dict[Source, Reading[bool]]:
            extra = {source for item in items for source in item.current.sources}
            return capture_activity(self.capture.current, self.recorder.current, extra)

        self.capture_activity = Observable(activity())
        self.detach_capture = [
            provider.subscribe(lambda _: self.capture_activity.publish(activity()))
            for provider in (self.capture, self.recorder, *items)
        ]
        self.snapshot: Snapshot | None = None
        self.monitor = (macos.Monitor if DARWIN else PipeWire)(
            lambda state: GLib.idle_add(self.media, state)
        )
        self.audio = Targets(self.pool, report, self.monitor)
        self.light = Targets(self.pool, report)
        host = macos if DARWIN else radios
        self.wifi = Radio(self.pool, report, "Wi-Fi", lambda on: host.wireless(on))
        self.mobile = Radio(self.pool, report, "Mobile Data", lambda on: host.mobile(on))
        self.bluetooth = Radio(self.pool, report, "Bluetooth", lambda on: host.bluetooth(on))
        self.session = login.SessionActions(self.pool, report, nested=environment.nested)
        self.keyboard = keyboard.Keyboard(self.pool, report, nested=environment.nested)
        self.power = power.PowerProfiles(self.pool, report)
        reader = macos.connection if DARWIN else network.connection
        self.link = Device[network.Connection](self.pool, report, "network", reader)
        self.devices = (
            self.wifi,
            self.mobile,
            self.bluetooth,
            self.power,
            self.keyboard,
            *self.session.capabilities.values(),
            self.link,
            self.light,
            self.audio,
            *self.controls.values(),
        )
        self.pending: set[Callable[[], None]] = set()
        self.flush_timer = 0
        self.watches = [
            dbus.Watch(
                network.NM,
                lambda: self.schedule(self.wifi.refresh, self.mobile.refresh, self.link.refresh),
                self.signal,
                properties=(network.NM, network.NM + ".Device", network.NM + ".Device.Wireless"),
                events=((network.NM, "DeviceAdded"), (network.NM, "DeviceRemoved")),
            ),
            CameraWatch(lambda: self.schedule(self.controls[Source.CAMERA].refresh)),
            dbus.Watch(
                network.MM,
                lambda: self.schedule(self.mobile.refresh, self.link.refresh),
                self.signal,
                properties=(network.MM + ".Modem", network.MM + ".Modem.Modem3gpp"),
                events=HOTPLUG,
            ),
            dbus.Watch(
                radios.BLUEZ,
                lambda: self.schedule(self.bluetooth.refresh),
                self.signal,
                properties=(radios.ADAPTER, "org.bluez.Device1"),
                events=HOTPLUG,
            ),
            dbus.Watch(
                power.SERVICE,
                lambda: self.schedule(self.power.refresh),
                self.signal,
                properties=(power.SERVICE,),
            ),
            dbus.Watch(
                login.SERVICE,
                self.refresh_session,
                self.signal,
                path=login.PATH,
                properties=(login.MANAGER,),
                events=tuple(
                    (login.MANAGER, name) for name in ("PrepareForSleep", "SessionNew", "SessionRemoved")
                ),
            ),
        ]
        self.light.refresh()
        # The PipeWire snapshot (or stream failure) starts the first mic read.
        self.recorder.refresh()
        self.timers = [
            GLib.timeout_add_seconds(1, self.scan_recorders),
            GLib.timeout_add_seconds(5, self.sample),
            GLib.timeout_add_seconds(60, self.reconcile),
        ]

    def schedule(self, *callbacks: Callable[[], None]) -> None:
        if self.stopped:
            return
        self.pending.update(callbacks)
        if not self.flush_timer:
            self.flush_timer = GLib.timeout_add(180, self.flush)

    def flush(self) -> None:
        self.flush_timer = 0
        pending, self.pending = self.pending, set()
        # A shared invalidation needs only one NetworkManager enumeration.
        # Busy radios already have their own ordering and verification rules.
        both = {self.wifi.refresh, self.mobile.refresh}
        if not DARWIN and both <= pending and not self.wifi.running and not self.mobile.running:
            pending -= both
            inventory = self.pool.submit(radios.network_devices)
            self.wifi.refresh_from(inventory, lambda data: radios.wireless(inventory=data))
            self.mobile.refresh_from(inventory, lambda data: radios.mobile(inventory=data))
        for refresh in pending:
            refresh()

    def refresh_session(self) -> None:
        if self.session.capabilities:
            self.schedule(*(device.refresh for device in self.session.capabilities.values()))

    def signal(self, interface: str, member: str, args: GLib.Variant) -> None:
        if interface == login.MANAGER:
            if member in ("SessionNew", "SessionRemoved"):
                self.refresh_session()
            elif member == "PrepareForSleep" and not args.unpack()[0]:
                self.resumed()
                self.reconcile()
        elif interface == OBJECTS and member in ("InterfacesAdded", "InterfacesRemoved"):
            names = args.unpack()[1]
            if radios.ADAPTER in names or "org.bluez.Device1" in names:
                self.schedule(self.bluetooth.refresh)
            if network.MM + ".Modem" in names:
                self.schedule(self.mobile.refresh, self.link.refresh)
        elif interface == network.NM and member in ("DeviceAdded", "DeviceRemoved"):
            self.schedule(self.wifi.refresh, self.mobile.refresh, self.link.refresh)
        elif interface == dbus.PROPERTIES and member == "PropertiesChanged":
            name, changed, invalidated = args.unpack()
            self.properties(name, set(changed).union(invalidated))

    def properties(self, name: str, keys: set[str]) -> None:
        if name == login.MANAGER and keys & {"BlockInhibited", "DelayInhibited"}:
            self.refresh_session()
        elif name == network.NM:
            common = keys & {"Devices", "NetworkingEnabled"}
            if common or keys & {"WirelessEnabled", "WirelessHardwareEnabled"}:
                self.schedule(self.wifi.refresh)
            if common or keys & {"WwanEnabled", "WwanHardwareEnabled"}:
                self.schedule(self.mobile.refresh)
            if common or keys & {
                "PrimaryConnection",
                "ActiveConnections",
                "State",
                "WirelessEnabled",
                "WwanEnabled",
            }:
                self.schedule(self.link.refresh)
        elif name == network.NM + ".Device" and keys & {"State", "Ip4Config", "Ip6Config"}:
            self.schedule(self.wifi.refresh, self.link.refresh)
        elif name == network.NM + ".Device.Wireless" and "ActiveAccessPoint" in keys:
            self.schedule(self.wifi.refresh, self.link.refresh)
        elif name.startswith(network.MM + ".Modem") and keys & {
            "State",
            "OperatorName",
            "AccessTechnologies",
        }:
            self.schedule(self.mobile.refresh, self.link.refresh)
        elif name == radios.ADAPTER and keys & {"Powered", "PowerState"}:
            self.schedule(self.bluetooth.refresh)
        elif name == "org.bluez.Device1" and keys & {"Connected", "Name", "Alias"}:
            self.schedule(self.bluetooth.refresh)
        elif name == power.SERVICE and keys & {"ActiveProfile", "Profiles"}:
            self.schedule(self.power.refresh)

    def media(self, state: Snapshot | None) -> None:
        if self.stopped:
            return
        if DARWIN:
            if isinstance(self.battery, macos.BatteryState):
                self.battery.refresh()
            self.schedule(self.wifi.refresh, self.link.refresh)
        old, self.snapshot = self.snapshot, state
        if state is None and isinstance(self.capture.current, Failed):
            return
        # Only a live graph can establish that the last input is gone.
        self.controls[Source.MIC].no_input = state is not None and not state.inputs
        if not old or not state or old.sources != state.sources:
            self.capture.publish(Ready(state.sources) if state else Failed("PipeWire unavailable"))
        if not old or not state:
            self.schedule(self.controls[Source.MIC].refresh, self.audio.refresh)
            return
        rerouted = old.routing_revision != state.routing_revision
        if rerouted or old.inputs != state.inputs:
            self.schedule(self.controls[Source.MIC].refresh)
        if rerouted or old.sinks != state.sinks:
            self.schedule(self.audio.refresh)
        if old.levels != state.levels:
            for sink in state.sinks:
                if (
                    old.levels.get(sink.ident) != state.levels.get(sink.ident)
                    and sink in self.audio.levels
                ):
                    self.schedule(self.audio.levels[sink].refresh)

    def scan_recorders(self) -> bool:
        # Direct Wayland recorders have no PipeWire node or change event.
        if not self.recorder.running:
            self.recorder.refresh()
        return GLib.SOURCE_CONTINUE

    def sample(self) -> bool:
        # NetworkManager can be running without managing the default route.
        # Sampling also recovers signal strength after an incomplete first read.
        self.schedule(self.link.refresh)
        for target, level in self.light.levels.items():
            if isinstance(target, displays.Display) and target.backlight and not level.blocked:
                level.refresh()
        return GLib.SOURCE_CONTINUE

    def reconcile(self) -> bool:
        for device in self.devices:
            self.schedule(device.refresh)
        for level in self.audio.levels.values():
            if self.snapshot is not None:
                self.schedule(level.refresh)
        # A monitor's own buttons do not emit events. Revisit DDC only on
        # this slow pass and wake, never when a panel or chooser is opened.
        for target, level in self.light.levels.items():
            if (
                isinstance(target, displays.Display)
                and target.bus
                and not level.blocked
                and time.monotonic() >= level.next_probe
                and not level.running
            ):
                self.schedule(level.refresh)
        return GLib.SOURCE_CONTINUE

    def stop(self) -> None:
        self.stopped = True
        for detach in self.detach_capture:
            detach()
        for watch in self.watches:
            watch.stop()
        for timer in self.timers:
            GLib.source_remove(timer)
        if self.flush_timer:
            GLib.source_remove(self.flush_timer)
        for device in self.devices:
            device.stop()
        self.capture.listeners.clear()
        self.recorder.stop()
        if self.battery:
            self.battery.stop()
        self.monitor.stop()
        self.pool.shutdown(wait=False, cancel_futures=True)
