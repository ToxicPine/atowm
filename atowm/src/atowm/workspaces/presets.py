"""Start a preset once, following mapped windows rather than keyboard focus."""

from __future__ import annotations

from concurrent.futures import Future
from typing import TYPE_CHECKING, TypedDict

from atowm_common.desktop import command
from atowm_viewer.client import RemoteApp

from atowm.model import Task, terminal_command
from atowm.scopes import native
from atowm.scopes.protocol import Request
from atowm.session.placement import Placement
from atowm.ui.bindings import GLib

if TYPE_CHECKING:
    from atowm.session.shell import Shell


class Window(TypedDict, total=False):
    localApp: str
    localCommand: list[str]
    remoteApp: str
    remoteCommand: list[str]
    rightOf: int
    below: int
    tabWith: int
    size: int


class Preset(TypedDict, total=False):
    local: list[Window]
    remote: list[Window]


def local_command(ui: Shell, entry: Window) -> list[str]:
    if "localCommand" in entry:
        return entry["localCommand"].copy()
    # Explicit choices can include local apps outside the SSH launcher filter.
    for _, _, app in ui.local_apps.entries(False):
        if not isinstance(app, RemoteApp) and app.get_id() == entry["localApp"]:
            try:
                return command(app)
            except GLib.Error as error:
                raise ValueError(str(error)) from error
    raise ValueError(f"Local application not found: {entry['localApp']}")


class Layout:
    def __init__(self, ui: Shell, task: Task, entries: list[Window]) -> None:
        self.ui, self.task, self.entries = ui, task, entries
        self.windows: dict[int, int] = {}
        self.owner = ""
        self.index = 1

    def start(self) -> None:
        self.ui.open(self.task)
        if self.ui.current is not self.task or not self.ui.available(self.task):
            return
        try:
            pid = self.launch(self.entries[0])
        except (ValueError, OSError) as error:
            self.ui.notifications.error("Could not launch controller", str(error))
            return
        if pid is not None and len(self.entries) > 1:
            self.owner = self.ui.control.owners[self.task.id]
            self.ui.starting[pid] = self

    def launch(self, entry: Window, request: Request | None = None) -> int | None:
        ui, task = self.ui, self.task
        viewer = None
        if "remoteApp" in entry:
            desktop = entry["remoteApp"]
            # The host validates the ID. Discovery may still be connecting.
            argv, viewer = ui.new_viewer(task, desktop, desktop.removesuffix(".desktop"))
        elif "remoteCommand" in entry:
            if not task.remote:
                raise ValueError("A remote command requires an SSH workspace")
            argv = terminal_command(task.project, command=entry["remoteCommand"])
        elif request is None and not task.remote:
            argv = task.command
        else:
            argv = local_command(ui, entry)

        placement = Placement(task, request) if request else None
        pid = ui.spawn(task, argv, placement=placement, controller=request is None, viewer=viewer)
        if placement:
            placement.result.add_done_callback(lambda result: GLib.idle_add(self.placed, result))
        return pid

    def active(self) -> bool:
        return self.ui.available(self.task) and self.ui.control.owners.get(self.task.id) == self.owner

    def mapped(self, window: int) -> None:
        self.windows[1] = window
        self.advance()

    def advance(self) -> None:
        # Serialize reservations so each split and resize precedes the next.
        while self.active() and self.index < len(self.entries):
            entry = self.entries[self.index]
            self.index += 1
            anchor = entry.get("rightOf") or entry.get("below") or entry["tabWith"]
            if anchor not in self.windows:
                continue  # A failed dependency must not redirect a launch.
            request = Request(op="tab", anchor=self.windows[anchor], wait_for_tiled=True)
            if "tabWith" not in entry:
                request.update(op="split", axis="horizontal" if "rightOf" in entry else "vertical")
            try:
                self.launch(entry, request)
                return
            except (OSError, ValueError) as error:
                self.failed(error)

    def placed(self, result: Future[dict[str, int]]) -> None:
        if not self.active():
            return
        try:
            window = result.result()["window"]
            self.windows[self.index] = window
            if size := self.entries[self.index - 1].get("size"):
                native.operate(self.task, Request(op="resize", window=window, percent=size))
        except (OSError, ValueError) as error:
            self.failed(error)
        self.advance()

    def failed(self, error: Exception) -> None:
        self.ui.notifications.error(
            f"Could not arrange window {self.index} in {self.task.title}", str(error)
        )
