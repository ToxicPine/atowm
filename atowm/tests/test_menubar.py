from __future__ import annotations

import json
import socket
import tempfile
import threading
import unittest
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import TextIO

from atowm.status.menubar import Item, MenuBar
from atowm.ui.bindings import GLib

BAR = [
    {"id": 1, "title": "Apple", "enabled": True, "submenu": True},
    {"id": 2, "title": "Notes", "enabled": True, "submenu": True},
]
NOTES = [
    {
        "id": 3,
        "title": "Paste and Match Style",
        "enabled": False,
        "submenu": False,
        "key": "V",
        "modifiers": ["command", "shift", "option"],
    },
    {"separator": True},
    {"id": 4, "title": "", "enabled": True, "submenu": True},
]


class Application:
    """Answers like the bridge, and announces a change before every reply."""

    def __init__(self, path: Path) -> None:
        self.pressed: list[int] = []
        self.stream: socket.socket | None = None
        self.listener = socket.socket(socket.AF_UNIX)
        self.listener.bind(str(path))
        self.listener.listen()
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self) -> None:
        while True:
            try:
                self.stream, _ = self.listener.accept()
            except OSError:
                return
            # The menu bar hangs up without warning.
            with suppress(ConnectionError), self.stream, self.stream.makefile("rw") as lines:
                for line in lines:
                    self.answer(json.loads(line), lines)

    def answer(self, request: dict, lines: TextIO) -> None:
        if request["op"] == "press":
            self.pressed.append(request["id"])
            reply = {"error": "refused"}
        else:
            reply = {"items": NOTES if request["id"] else BAR}
        if request["id"]:
            lines.write(json.dumps({"changed": True}) + "\n")
        lines.write(json.dumps(reply) + "\n")
        lines.flush()


class MenuBarTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.errors: list[tuple[str, str]] = []
        self.application = Application(Path(directory.name) / "menu-7.sock")
        self.addCleanup(self.application.listener.close)
        self.menus = MenuBar(Path(directory.name), lambda *error: self.errors.append(error))
        self.addCleanup(self.menus.stop)

    def wait(self, ready: Callable[[], object]) -> None:
        expired: list[bool] = []
        GLib.timeout_add(5000, lambda: expired.append(True))
        while not ready():
            self.assertFalse(expired, "nothing arrived")
            GLib.MainContext.default().iteration(True)

    def focus(self, ident: int, pid: int) -> None:
        self.menus.event({"change": "focus", "container": {"id": ident, "pid": pid}})

    def test_follows_focus(self) -> None:
        self.focus(1, 7)
        self.wait(lambda: self.menus.current)
        self.assertEqual([item.title for item in self.menus.current], ["Notes"])
        # Another window without menus leaves their row in place until the
        # application closes.
        self.focus(2, 8)
        self.assertEqual(self.menus.current, ())
        self.assertTrue(self.menus.needed.current)
        self.menus.event({"change": "close", "container": {"id": 1, "pid": 7}})
        self.assertFalse(self.menus.needed.current)

    def test_returns_after_an_outage(self) -> None:
        # A remote application's menus go with its connection, and come back.
        self.focus(1, 7)
        self.wait(lambda: self.menus.current)
        assert self.application.stream
        self.application.stream.shutdown(socket.SHUT_RDWR)
        self.wait(lambda: not self.menus.current)
        self.wait(lambda: self.menus.current)

    def test_replies_survive_unrelated_changes(self) -> None:
        self.focus(1, 7)
        self.wait(lambda: self.menus.current)
        menus: list[tuple[Item, ...]] = []
        self.menus.request(menus.append, 2)
        self.wait(lambda: menus)
        paste, divider, untitled = menus[0]
        self.assertEqual((paste.shortcut, paste.enabled), ("⌥⇧⌘V", False))
        self.assertTrue(divider.separator)
        self.assertFalse(untitled.separator)
        self.menus.press(paste)
        self.wait(lambda: self.errors)
        self.assertEqual(self.application.pressed, [3])
        self.assertEqual(self.errors, [("Could not choose Paste and Match Style", "refused")])


if __name__ == "__main__":
    unittest.main()
