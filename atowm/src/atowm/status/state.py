"""Session state. Signals invalidate bounded worker reads, views only observe."""

from __future__ import annotations

import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor

from atowm.reading import Failed, Ready, State, Unavailable
from atowm.status import dbus, displays, network, power, system
from atowm.status.battery import BatteryMonitor
from atowm.status.capture import PipeWire, Snapshot, Source, direct_recorder
from atowm.status.device import Device, Report
from atowm.status.devices import CameraWatch
from atowm.status.indicators import CaptureControl
from atowm.status.targets import Targets
from atowm.ui.bindings import GLib

LOGIN = "org.freedesktop.login1"
OBJECTS = "org.freedesktop.DBus.ObjectManager"
HOTPLUG = ((OBJECTS, "InterfacesAdded"), (OBJECTS, "InterfacesRemoved"))


class Radio(Device[system.RadioState]):
    def __init__(
        self, pool: ThreadPoolExecutor, report: Report, name: str, operation: system.RadioOperation
    ) -> None:
        self.operation = operation
        self.retry = 0
        self.deadline = 0.0
        super().__init__(pool, report, name, lambda: operation(None), absent="No adapter")

    def observe_inventory(
        self,
        result: Future[system.NetworkDevices],
        lookup: Callable[[system.NetworkDevices], system.RadioState | None],
    ) -> None:
        # Reserve this queue until the inventory and per-radio detail are in.
        # Never wait on another worker from inside the pool.
        self.running = True

        def ready() -> None:
            if not self.stopped:
                self.start(lambda: lookup(result.result()), None)

        result.add_done_callback(lambda _: GLib.idle_add(ready))

    def toggle(self, on: bool) -> None:
        if isinstance(self.current, Unavailable) or self.current.value.enabled is None:
            return
        if self.retry:
            GLib.source_remove(self.retry)
            self.retry = 0
            self.running = False
        self.deadline = time.monotonic() + 5
        self.submit(lambda: self.operation(on), system.RadioState(on, self.current.value.detail))

    def confirmed_write(self, value: system.RadioState) -> bool:
        if value.enabled is None:
            raise ValueError(value.detail)
        if not isinstance(self.current, Unavailable) and value.enabled == self.current.value.enabled:
            return True
        if time.monotonic() >= self.deadline:
            raise ValueError("The device did not confirm the change.")
        # Acknowledgement can precede the change. Retry just the read without
        # sleeping a worker or publishing an intermediate switch position.
        self.retry = GLib.timeout_add(250, self.read_back)
        return False

    def read_back(self) -> None:
        self.retry = 0
        self.start(self.read, "value")

    def stop(self, *, disconnected: bool = False) -> None:
        if self.retry:
            GLib.source_remove(self.retry)
        super().stop(disconnected=disconnected)


class SystemState:
    def __init__(self, report: Report, *, battery: bool, resumed: Callable[[], None]) -> None:
        self.resumed = resumed
        # Slow DDC and service timeouts cannot occupy the shell's action pool.
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="status")
        self.stopped = False
        self.quiet = False
        self.battery = BatteryMonitor() if battery else None
        self.capture = State[frozenset[Source]]()
        self.controls = {
            source: CaptureControl(source, self.pool, report) for source in (Source.MIC, Source.CAMERA)
        }
        self.recorder = Device[bool](self.pool, report, "screen recorder", direct_recorder)
        self.snapshot: Snapshot | None = None
        self.monitor = PipeWire(lambda state: GLib.idle_add(self.media, state))
        self.audio = Targets(self.pool, report, self.monitor)
        self.light = Targets(self.pool, report)
        self.wifi = Radio(self.pool, report, "Wi-Fi", lambda on: system.wireless(on))
        self.mobile = Radio(self.pool, report, "Mobile Data", lambda on: system.mobile(on))
        self.bluetooth = Radio(self.pool, report, "Bluetooth", lambda on: system.bluetooth(on))
        self.power = Device[power.Profiles](self.pool, report, "power mode", lambda: power.profiles())
        self.link = Device[tuple[network.Link, str, str]](
            self.pool, report, "network", network.connection
        )
        self.devices = (
            self.wifi,
            self.mobile,
            self.bluetooth,
            self.power,
            self.link,
            self.light,
            self.audio,
            *self.controls.values(),
        )
        self.first_power_read = True
        self.pending: set[Callable[[], None]] = set()
        self.flush_timer = 0
        self.network_manager = dbus.Watch(
            network.NM,
            lambda: self.schedule(self.wifi.refresh, self.mobile.refresh, self.link.refresh),
            self.signal,
            properties=(network.NM, network.NM + ".Device", network.NM + ".Device.Wireless"),
            events=((network.NM, "DeviceAdded"), (network.NM, "DeviceRemoved")),
        )
        self.watches = [
            self.network_manager,
            CameraWatch(lambda: self.schedule(self.controls[Source.CAMERA].refresh)),
            dbus.Watch(
                network.MM,
                lambda: self.schedule(self.mobile.refresh, self.link.refresh),
                self.signal,
                properties=(network.MM + ".Modem", network.MM + ".Modem.Modem3gpp"),
                events=HOTPLUG,
            ),
            dbus.Watch(
                system.BLUEZ,
                lambda: self.schedule(self.bluetooth.refresh),
                self.signal,
                properties=(system.ADAPTER, "org.bluez.Device1"),
                events=HOTPLUG,
            ),
            dbus.Watch(
                power.SERVICE,
                self.power_changed,
                self.signal,
                properties=(power.SERVICE,),
            ),
            dbus.Watch(
                LOGIN, lambda: None, self.signal, events=((LOGIN + ".Manager", "PrepareForSleep"),)
            ),
        ]
        self.light.refresh()
        self.controls[Source.MIC].refresh()
        self.recorder.refresh()
        self.timers = [
            GLib.timeout_add_seconds(1, self.scan_recorders),
            GLib.timeout_add_seconds(5, self.sample),
            GLib.timeout_add_seconds(60, self.reconcile),
        ]

    def power_changed(self) -> None:
        # Module-only installs can rely on activation. Request it once on
        # the initial owner notification, never after an intentional stop.
        if self.first_power_read:
            self.first_power_read = False
            self.power.start(lambda: power.read_profiles(activate=True), None)
        else:
            self.schedule(self.power.refresh)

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
        if both <= pending and not self.wifi.running and not self.mobile.running:
            pending -= both
            inventory = self.pool.submit(system.network_devices)
            self.wifi.observe_inventory(inventory, lambda data: system.wireless(inventory=data))
            self.mobile.observe_inventory(inventory, lambda data: system.mobile(inventory=data))
        for refresh in pending:
            refresh()

    def signal(self, interface: str, member: str, args: GLib.Variant) -> None:
        if interface == LOGIN + ".Manager" and member == "PrepareForSleep":
            if not args.unpack()[0]:
                self.resumed()
                self.reconcile()
        elif interface == OBJECTS and member in ("InterfacesAdded", "InterfacesRemoved"):
            names = args.unpack()[1]
            if system.ADAPTER in names or "org.bluez.Device1" in names:
                self.schedule(self.bluetooth.refresh)
            if network.MM + ".Modem" in names:
                self.schedule(self.mobile.refresh, self.link.refresh)
        elif interface == network.NM and member in ("DeviceAdded", "DeviceRemoved"):
            self.schedule(self.wifi.refresh, self.mobile.refresh, self.link.refresh)
        elif interface == dbus.PROPERTIES and member == "PropertiesChanged":
            name, changed, invalidated = args.unpack()
            self.properties(name, set(changed).union(invalidated))

    def properties(self, name: str, keys: set[str]) -> None:
        if name == network.NM:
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
        elif name == system.ADAPTER and keys & {"Powered", "PowerState"}:
            self.schedule(self.bluetooth.refresh)
        elif name == "org.bluez.Device1" and keys & {"Connected", "Name", "Alias"}:
            self.schedule(self.bluetooth.refresh)
        elif name == power.SERVICE and keys & {"ActiveProfile", "Profiles"}:
            self.schedule(self.power.refresh)

    def media(self, state: Snapshot | None) -> None:
        if self.stopped:
            return
        old, self.snapshot = self.snapshot, state
        if state is None and isinstance(self.capture.current, Failed):
            return
        self.controls[Source.MIC].no_input = bool(
            state and not state.inputs and not state.defaults.get("default.audio.source")
        )
        if not old or not state or old.sources != state.sources:
            self.capture.publish(Ready(state.sources) if state else Failed("PipeWire unavailable"))
        if not old or not state:
            self.schedule(self.controls[Source.MIC].refresh, self.audio.refresh)
            return
        if old.inputs != state.inputs or old.defaults.get("default.audio.source") != state.defaults.get(
            "default.audio.source"
        ):
            self.schedule(self.controls[Source.MIC].refresh)
        if old.sinks != state.sinks or old.defaults.get("default.audio.sink") != state.defaults.get(
            "default.audio.sink"
        ):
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
        # Signal strength, unmanaged links and kernel backlights have no
        # reliable change event. Do not scan APs or poll every DDC bus here.
        link = self.link.current
        # With NetworkManager, a wired or offline link changes by signal.
        # Keep sampling wireless strength and non-NM routes.
        if (
            isinstance(link, Unavailable)
            or not self.network_manager.owner
            or link.value[0].strength is not None
        ):
            self.schedule(self.link.refresh)
        for target, level in self.light.levels.items():
            if isinstance(target, displays.Display) and target.backlight and level.powered:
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
                and level.powered
                and time.monotonic() >= level.next_probe
                and not level.running
            ):
                self.schedule(level.refresh)
        return GLib.SOURCE_CONTINUE

    def stop(self) -> None:
        self.stopped = True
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
