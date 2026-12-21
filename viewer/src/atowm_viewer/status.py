"""Local feedback stays responsive when the remote display stops responding."""

import logging

import gi
from atowm_common.colors import ui_colors

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gio, GLib, Gtk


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
        border: 1px solid transparent;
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
    #viewer #heading { font-weight: bold; }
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
        veil = Gtk.EventBox(name="veil")
        self.add(veil)
        message = Gtk.Box(name="message", spacing=14, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        veil.add(message)
        self.spinner = Gtk.Spinner()
        message.add(self.spinner)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        message.add(text)
        self.heading = Gtk.Label(name="heading", xalign=0)
        text.add(self.heading)
        text.add(Gtk.Label(name="detail", label="Input paused until the picture returns", xalign=0))

    def show_reason(self, reason: str) -> None:
        self.heading.set_text(reason)
        self.spinner.start()
        self.set_reveal_child(True)

    def clear(self) -> None:
        self.set_reveal_child(False)
        self.spinner.stop()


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
