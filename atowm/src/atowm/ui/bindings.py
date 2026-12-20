"""Pin the ABI before loading any dynamic GObject namespaces."""

from typing import TYPE_CHECKING

import gi

gi.require_version("GioUnix", "2.0")
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GtkVnc", "2.0")
gi.require_version("GtkLayerShell", "0.1")

from gi.repository import Gdk, Gio, GioUnix, GLib, GObject, Gtk, Pango

if TYPE_CHECKING:
    # These typelibs are absent from the upstream GTK 3 stubs.
    import GtkLayerShell as Layer
    import GtkVnc
    import GVnc
else:
    from gi.repository import GtkLayerShell as Layer
    from gi.repository import GtkVnc, GVnc

__all__ = ["GLib", "GObject", "GVnc", "Gdk", "Gio", "GioUnix", "Gtk", "GtkVnc", "Layer", "Pango"]
