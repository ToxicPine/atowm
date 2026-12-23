"""Join workspace events and desktop notifications on the GTK thread."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from atowm.model import Task
from atowm.notifications.bus import NotificationBus
from atowm.notifications.feed import Feed, Notice, Policy
from atowm.notifications.inbox import Inbox
from atowm.notifications.previews import Previews

if TYPE_CHECKING:
    from atowm.session.shell import Shell
    from atowm.ui.bindings import Gdk, Gtk


class Notifications:
    def __init__(self, ui: Shell, policy: Policy) -> None:
        self.ui = ui
        self.bus = NotificationBus(self.push, self.withdraw)
        self.feed = Feed(policy, self.bus.closed)
        self.previews = Previews(ui.catalogue, self.feed, self.open, lambda: ui.focused_monitor)

    def changed(self) -> None:
        if isinstance(self.ui.prompt, Inbox):
            self.ui.prompt.refresh()
        self.previews.render()

    def push(self, item: Notice, replace: int = 0) -> int:
        preview = not self.feed.quiet.current
        ident = self.feed.push(item, replace, preview)
        if item.transient and not preview and not isinstance(self.ui.prompt, Inbox):
            self.feed.remove(ident, 1)
        self.changed()
        return ident

    def error(
        self,
        title: str,
        detail: str,
        replace: int = 0,
        *,
        transient: bool = False,
        dialog: Gtk.Window | None = None,
        action: tuple[str, Callable[[], None]] | None = None,
    ) -> int:
        item = Notice(
            "atowm",
            title,
            detail,
            urgent=True,
            internal=True,
            transient=transient,
            default_action=action,
        )
        ident = self.feed.push(item, replace)
        self.previews.prioritize(ident, dialog)
        self.changed()
        return ident

    def attention(self, task: Task) -> None:
        previous = next((n.id for n in self.feed.history.values() if n.task == task.id), 0)
        self.push(Notice("Workspace", task.title, task.attention, task=task.id, urgent=True), previous)

    def acknowledge(self, task: Task) -> None:
        for item in self.feed.history.values():
            if item.task == task.id:
                self.feed.mark_read(item)
                self.changed()
                break

    def open(self, ident: int = 0, monitor: Gdk.Monitor | None = None) -> None:
        if self.ui.prompt or self.ui.form or self.ui.help:
            return
        self.ui.prompt = Inbox(self.ui, ident, monitor)

    def end_review(self) -> None:
        for item in list(self.feed.history.values()):
            if item.transient and item.id not in self.feed.queue:
                self.feed.remove(item.id, 1)

    def withdraw(self, ident: int) -> bool:
        item = self.feed.history.get(ident)
        if not item or item.task or item.internal:
            return False
        self.feed.remove(ident, 3)
        self.changed()
        return True

    def remove(self, ident: int) -> None:
        item = self.feed.history.get(ident)
        if item and item.task:
            for task in self.ui.catalogue.tasks:
                if task.id == item.task and task.attention:
                    if not self.ui.edit_workspace(task, "ack"):
                        return
                    break
        self.feed.remove(ident)
        self.changed()

    def actions(self, item: Notice) -> tuple[tuple[str, str], ...]:
        if item.task and any(t.id == item.task for t in self.ui.catalogue.tasks):
            return (("default", "Open workspace"),)
        if item.default_action:
            return (("default", item.default_action[0]),)
        return item.actions

    def invoke(self, ident: int, key: str) -> None:
        item = self.feed.history.get(ident)
        if item is None or key not in dict(self.actions(item)):
            return
        if item.task:
            self.ui.open(next(t for t in self.ui.catalogue.tasks if t.id == item.task))
        elif item.default_action:
            self.remove(ident)
            item.default_action[1]()
        else:
            self.bus.invoke(item.id, key)
            if not item.resident:
                self.remove(ident)

    def stop(self) -> None:
        self.previews.stop()
        self.bus.stop()
