"""Local feedback stays responsive when the remote display stops responding."""

import logging

import gi
from atowm_common.colors import ui_colors

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gio, GLib, Gtk, Pango


def style(window: Gtk.Window) -> None:
    colors = ui_colors()
    css = (
        """
    #viewer, #viewer button {
        background: %(canvas)s;
        color: %(text)s;
        font: 13px "DejaVu Sans", sans-serif;
        text-shadow: none;
        box-shadow: none;
    }
    #viewer button {
        border: 1px solid %(borderStrong)s;
        border-radius: 0;
        min-height: 20px;
        padding: 5px 9px;
    }
    #viewer button:hover { background: %(borderStrong)s; }
    #viewer button:focus { border-color: %(focus)s; }
    #viewer #veil { background: alpha(%(scrim)s, .58); }
    #viewer #message {
        background: %(surface)s;
        color: %(text)s;
        border: 1px solid %(borderStrong)s;
        padding: 16px 22px;
    }
    #viewer #heading { font-size: 15px; font-weight: bold; }
    #viewer #detail { color: %(textHint)s; font-size: 12px; }
    """
        % colors
    )
    provider = Gtk.CssProvider()
    provider.load_from_data(css.encode())
    window.set_name("viewer")
    Gtk.StyleContext.add_provider_for_screen(
        window.get_screen(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )


class Pause(Gtk.Revealer):
    def __init__(self) -> None:
        super().__init__(transition_type=Gtk.RevealerTransitionType.CROSSFADE, transition_duration=180)
        self.connect("notify::child-revealed", self.hide_when_clear)
        veil = Gtk.EventBox(name="veil")
        self.add(veil)
        message = Gtk.Box(
            name="message",
            orientation=Gtk.Orientation.VERTICAL,
            spacing=14,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
        )
        veil.add(message)
        row = Gtk.Box(spacing=12)
        message.add(row)
        self.spinner = Gtk.Spinner()
        row.add(self.spinner)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        row.add(text)
        self.heading = Gtk.Label(name="heading", xalign=0, max_width_chars=44)
        self.heading.set_ellipsize(Pango.EllipsizeMode.END)
        text.add(self.heading)
        self.detail = Gtk.Label(name="detail", xalign=0, max_width_chars=52, wrap=True)
        self.detail.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        text.add(self.detail)
        self.buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        message.add(self.buttons)

    def present(
        self, heading: str, detail: str, button: Gtk.Button | None = None, *, busy: bool = False
    ) -> None:
        self.heading.set_text(heading)
        self.detail.set_text(detail)
        self.spinner.set_visible(busy)
        if busy:
            self.spinner.start()
        else:
            self.spinner.stop()
        for child in self.buttons.get_children():
            self.buttons.remove(child)
        if button:
            self.buttons.add(button)
            button.show()
        self.buttons.set_visible(button is not None)
        self.show()
        self.set_reveal_child(True)

    def clear(self) -> None:
        self.set_reveal_child(False)
        self.spinner.stop()
        self.hide_when_clear()

    def hide_when_clear(self, *_: object) -> None:
        # A transparent overlay still takes pointer events on GTK 3. Unmap
        # its input window once the fade finishes, even on a quick reversal.
        if not self.get_reveal_child() and not self.get_child_revealed():
            self.hide()


def notify_ended(name: str, destination: str) -> None:
    # The viewer exits immediately. Let the notifier finish independently.
    try:
        Gio.Subprocess.new(
            [
                "notify-send",
                "--app-name=atowm",
                "--",
                "Remote window closed",
                f"{name} on {destination} is no longer running.",
            ],
            Gio.SubprocessFlags.NONE,
        )
    except GLib.Error as error:
        logging.warning("Could not send notification: %s", error)
