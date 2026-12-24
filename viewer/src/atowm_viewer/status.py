"""Local feedback stays responsive when the remote display stops responding."""

import logging
from pathlib import Path

import gi
from atowm_common.gtk import LINE_GAP, NOTICE_WIDTH, load_style, show_truncated, wrap_body

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gio, GLib, Gtk, Pango

MIN_MESSAGE_WIDTH = 288


def style(window: Gtk.Window) -> None:
    window.set_name("viewer")
    load_style(window.get_screen(), Path(__file__).with_name("status.css"))


class Message(Gtk.Box):
    def do_get_preferred_width(self) -> tuple[int, int]:
        # Clamp the whole card's natural width so it can still shrink in a narrow tile.
        minimum, natural = Gtk.Box.do_get_preferred_width(self)
        return minimum, max(minimum, MIN_MESSAGE_WIDTH, min(natural, NOTICE_WIDTH))


class Pause(Gtk.Revealer):
    def __init__(self) -> None:
        super().__init__(transition_type=Gtk.RevealerTransitionType.CROSSFADE, transition_duration=180)
        self.connect("notify::child-revealed", self.hide_when_clear)
        veil = Gtk.EventBox(name="veil")
        self.add(veil)
        self.message = Message(
            name="message",
            orientation=Gtk.Orientation.VERTICAL,
            halign=Gtk.Align.CENTER,
            valign=Gtk.Align.CENTER,
        )
        veil.add(self.message)
        row = Gtk.Box(name="statusRow", spacing=12)
        self.message.add(row)
        self.spinner = Gtk.Spinner(valign=Gtk.Align.CENTER)
        row.add(self.spinner)
        # The wrapped label supplies half the line gap, as in the inbox.
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=LINE_GAP // 2)
        row.add(text)
        self.heading = Gtk.Label(name="heading", xalign=0)
        self.detail = Gtk.Label(name="detail", xalign=0)
        wrap_body(self.detail)
        # A long SSH error must leave room for Back in a narrow split.
        self.detail.set_lines(4)
        for label in (self.heading, self.detail):
            label.set_ellipsize(Pango.EllipsizeMode.END)
            label.set_has_tooltip(True)
            label.connect("query-tooltip", show_truncated)
            text.add(label)
        self.actions = Gtk.Box()
        self.actions.get_style_context().add_class("noticeActions")
        choices = Gtk.Box()
        choices.get_style_context().add_class("noticeChoices")
        self.back = Gtk.Button(label="Back")
        choices.add(self.back)
        self.actions.add(choices)
        self.message.add(self.actions)

    def present(self, heading: str, detail: str, *, busy: bool) -> None:
        self.heading.set_text(heading)
        self.detail.set_text(" ".join(detail.splitlines()))
        self.detail.set_visible(bool(detail))
        self.spinner.set_visible(busy)
        if busy:
            self.spinner.start()
        else:
            self.spinner.stop()
        self.actions.set_visible(not busy)
        self.show()
        self.set_reveal_child(True)
        if not busy:
            self.back.grab_focus()

    def clear(self) -> None:
        self.set_reveal_child(False)
        self.spinner.stop()
        self.hide_when_clear()

    def hide_when_clear(self, *_: object) -> None:
        # A transparent overlay still takes pointer events on GTK 3. Unmap
        # its input window once the fade finishes, even on a quick reversal.
        if not self.get_reveal_child() and not self.get_child_revealed():
            self.hide()


def notify(title: str, body: str) -> None:
    # The viewer exits immediately. Let the notifier finish independently.
    try:
        Gio.Subprocess.new(
            ["notify-send", "--app-name=atowm", "--", title, body],
            Gio.SubprocessFlags.NONE,
        )
    except GLib.Error as error:
        logging.warning("Could not send notification: %s", error)
