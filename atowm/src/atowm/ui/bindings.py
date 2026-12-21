"""Pin the ABI before loading any dynamic GObject namespaces."""

from typing import TYPE_CHECKING

import gi

gi.require_version("GioUnix", "2.0")
gi.require_version("Gtk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GtkLayerShell", "0.1")

from gi.repository import Gdk, GdkPixbuf, Gio, GioUnix, GLib, GObject, Gtk, Pango

if TYPE_CHECKING:
    # This typelib is absent from the upstream GTK 3 stubs.
    import GtkLayerShell as Layer
else:
    from gi.repository import GtkLayerShell as Layer

__all__ = ["GLib", "GObject", "Gdk", "GdkPixbuf", "Gio", "GioUnix", "Gtk", "Layer", "Pango"]
