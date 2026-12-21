"""SSH status for the workspace visible on one monitor."""

from collections.abc import Callable

from atowm.reading import Failed, Reading, Ready, Unavailable
from atowm.session.ssh import Connection
from atowm.ui import glyphs
from atowm.ui.bindings import Gtk, Pango
from atowm.ui.widgets import label, set_class


class Server(Gtk.Box):
    def __init__(self) -> None:
        super().__init__(spacing=4)
        self.connection: Connection | None = None
        self.detach: list[Callable[[], None]] = []
        self.connect("destroy", lambda _: self.display(None))
        self.add(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        self.icon = glyphs.Icon(glyphs.SERVER)
        self.add(self.icon)
        self.name = label("", "linkName", 28)
        self.name.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self.add(self.name)
        self.show_all()
        self.set_no_show_all(True)
        self.hide()

    def display(self, connection: Connection | None) -> None:
        if connection is self.connection:
            return
        for unsubscribe in self.detach:
            unsubscribe()
        self.detach.clear()
        self.connection = connection
        if connection is None:
            self.hide()
            return
        self.detach.append(connection.login.subscribe(self.update))
        self.detach.append(connection.subscribe(self.update))
        self.show()

    def update(self, _: Reading[str]) -> None:
        connection = self.connection
        if not connection:
            return
        login = connection.login.current
        name = connection.target.destination if isinstance(login, Unavailable) else login.value
        state = "retrying"
        if isinstance(connection.current, Ready):
            state = "connected"
        elif isinstance(connection.current, Failed):
            state = "unreachable"
        labels = {"connected": "Connected", "retrying": "Connecting", "unreachable": "Unreachable"}
        for key in labels:
            set_class(self.icon, "ssh-" + key, state == key)
        self.name.set_text(name)
        port = connection.target.port
        endpoint = name + (f":{port}" if port else "")
        tip = f"SSH · {endpoint} · {labels[state]}"
        self.name.set_tooltip_text(tip)
        self.icon.set_tooltip_text(tip)
        self.name.get_accessible().set_name(tip)
