"""SSH status for the workspace visible on one monitor."""

from atowm.session.ssh import Connection
from atowm.ui import glyphs
from atowm.ui.bindings import Gtk, Pango
from atowm.ui.widgets import label, set_class


class Server(Gtk.Box):
    def __init__(self) -> None:
        super().__init__(spacing=4)
        self.previous: tuple[str, int | None, str] | None = None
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
        if connection is None:
            self.previous = None
            self.hide()
            return
        state = connection.state()
        current = connection.name, connection.target.port, state
        if self.previous == current:
            return
        self.previous = current
        labels = {"connected": "Connected", "retrying": "Connecting", "unreachable": "Unreachable"}
        for key in labels:
            set_class(self.icon, "ssh-" + key, state == key)
        self.name.set_text(connection.name)
        port = connection.target.port
        endpoint = connection.name + (f":{port}" if port else "")
        tip = f"SSH · {endpoint} · {labels[state]}"
        self.name.set_tooltip_text(tip)
        self.icon.set_tooltip_text(tip)
        self.name.get_accessible().set_name(tip)
        self.show()
