"""Session-owned logind capabilities and one-shot desktop actions."""

import os
from concurrent.futures import Future, ThreadPoolExecutor
from enum import Enum
from functools import partial

from atowm.reading import Ready
from atowm.session import sway
from atowm.status import dbus
from atowm.status.device import Device, Report, error_detail
from atowm.ui.bindings import GLib

SERVICE = "org.freedesktop.login1"
MANAGER = SERVICE + ".Manager"
PATH = "/org/freedesktop/login1"


class Action(Enum):
    SUSPEND = "Suspend"
    LOGOUT = "Log out"
    REBOOT = "Restart"
    POWER_OFF = "Power off"


METHODS = {Action.SUSPEND: "Suspend", Action.REBOOT: "Reboot", Action.POWER_OFF: "PowerOff"}


def capability(action: Action) -> str | None:
    (answer,) = dbus.call(
        SERVICE, PATH, MANAGER, "Can" + METHODS[action], None, "(s)", timeout_ms=3000
    ).unpack()
    if answer == "no":
        raise PermissionError
    if answer == "na":
        return None
    if answer not in ("yes", "challenge"):
        raise ValueError("Unknown availability")
    return answer


def perform(action: Action) -> None:
    if action is Action.LOGOUT:
        sway.command("exit")
    else:
        interactive = GLib.Variant("(b)", (True,))
        dbus.call(SERVICE, PATH, MANAGER, METHODS[action], interactive, "()", timeout_ms=120_000)


class SessionActions:
    def __init__(self, pool: ThreadPoolExecutor, report: Report) -> None:
        self.pool, self.report = pool, report
        self.busy = False
        # A nested compositor shares the host system bus. Never offer or probe
        # host power actions there, even when someone adds a custom binding.
        self.nested = bool(os.getenv("ATOWM_NESTED"))
        self.capabilities = {
            action: Device(
                pool, report, action.value, partial(capability, action), absent="Not supported"
            )
            for action in METHODS
            if not self.nested
        }

    def available(self, action: Action) -> bool:
        return action is Action.LOGOUT or (
            not self.nested and isinstance(self.capabilities[action].current, Ready)
        )

    def request(self, action: Action) -> None:
        # A request may outlive the menu while polkit asks for authentication.
        # Never queue or replay a second action behind it.
        if self.busy:
            return
        if not self.available(action):
            self.report(f"Could not {action.value.lower()}", "This action is no longer available.")
            return
        try:
            future = self.pool.submit(perform, action)
        except RuntimeError as error:
            self.report(f"Could not {action.value.lower()}", str(error))
            return
        self.busy = True
        future.add_done_callback(lambda result: GLib.idle_add(self.done, action, result))

    def done(self, action: Action, result: Future[None]) -> None:
        self.busy = False
        try:
            result.result()
        except Exception as error:
            self.report(f"Could not {action.value.lower()}", error_detail(error))
            if action in self.capabilities:
                self.capabilities[action].refresh()
