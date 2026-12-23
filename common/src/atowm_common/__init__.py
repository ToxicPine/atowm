"""Shared atowm utilities. Only the desktop module requires GObject bindings."""

import sys

# Kitty on macOS is a Cocoa app. Foot draws with the CPU, so it needs no GPU
# access through Wayland, and always closes with its command.
_MACOS = sys.platform == "darwin"
DEFAULT_TERMINAL = "foot" if _MACOS else "kitty"
CLOSING_TERMINAL = ["foot"] if _MACOS else ["kitty", "-o", "close_on_child_death=yes"]
