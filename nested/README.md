# atowm in a window

Run `nix run .#nested` or `nix run ./nested` from the repository root on a Linux Wayland desktop.
To start fullscreen, run `nix run .#nested -- --fullscreen` or, after installation, `atowm-nested --fullscreen`.

The [Hyprland session](../hyprland/README.md#in-a-window) has its own package, `nested-hyprland`, with the command `atowm-nested-hyprland`. The shortcuts, state folder and host requirements below apply to both.

## Install on NixOS

Add the [atowm flake input](../README.md#install) and include the following module in your `nixosSystem` configuration.

```nix
({ pkgs, ... }: {
  environment.systemPackages = [ atowm.packages.${pkgs.stdenv.hostPlatform.system}.nested ];
})
```

Rebuild and launch **atowm Nested** from GNOME, KDE Plasma or another Wayland desktop. This package leaves your login session and window manager unchanged.

## Using the window

Focus the window and press **Super+Return** for a terminal, **Super+N** for a project or **Super+/** for help. Close the window or press **Super+Shift+E** to exit.

Press **Super+Shift+F** to make the whole nested desktop fullscreen. Press it again to return to the window. **Super+F** still toggles fullscreen for the focused app inside Nested. Keyboard help lists the host window controls under **Nested window**.

The [keybinding configuration](../docs/keybindings.md#nested-sessions) also applies to the nested package. If the host reserves a Super shortcut, add **Alt**. For example, **Super+Alt+N** opens the project picker on GNOME. If the host captures a bare **Super** hold, use **Super+Alt+G** to show workspace numbers.

Switch keyboard layouts on the host. Nested Sway and its apps follow the host’s Wayland keymap and active layout, including changes made while the window is open. If the host supplies only raw keycodes, the session uses the default XKB layout.

The nested window requests a client-side titlebar with the desktop’s enamel finish and native window controls. A host that enforces server-side decorations draws its own frame.

The host shows its default arrow over the desktop and resize cursors on the outer frame. Nested apps and inner window borders cannot change, hide, lock or confine the pointer. Captures of the nested output omit it. On hosts without `wp_cursor_shape_manager_v1`, the window uses the frame's cursor theme.

The session has its own D-Bus and temporary runtime directory. Sway and its apps use `$XDG_STATE_HOME/atowm-nested` for state, including workspace history. Apps run as your user and share your files, including the optional [wallpaper configuration](../docs/desktop.md#wallpaper).

The host needs `wp_viewporter` and `wl_compositor` v4 or newer. Scaling follows `wp_fractional_scale_v1` when available. Otherwise, v6 hosts supply an integer scale and v4–5 hosts use 1×.

Run `nix flake check ./nested -L` on Linux to test launcher discovery, window identity, input, fullscreen, resizing, scaling and shutdown on virtual GNOME, KWin and Sway desktops.
