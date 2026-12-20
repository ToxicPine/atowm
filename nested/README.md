# atowm in a window

Run `nix run ./nested` from the repository root on a Linux Wayland desktop. Focus the window and press **Super+Shift+N** for a terminal, **Super+N** for a project or **Super+/** for help. Close the window or press **Super+Shift+E** to exit.

If the host reserves a shortcut, add **Alt**. For example, **Super+Alt+N** opens the project picker on GNOME.

The host controls the pointer throughout the window. Nested apps cannot replace or hide it. On hosts without `wp_cursor_shape_manager_v1`, the window uses the same cursor theme as its frame.

The session has its own D-Bus, runtime directory and history under `$XDG_STATE_HOME/atowm-nested`. Apps run as your user and share your files.

The host needs `wp_viewporter` and `wl_compositor` v4 or newer. Fractional scaling uses `wp_fractional_scale_v1` with an integer fallback. Run `nix flake check ./nested -L` to test resizing and scaling on GNOME and KWin.
