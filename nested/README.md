# atowm in a window

Run `nix run .#nested` or `nix run ./nested` from the repository root on a Linux Wayland desktop.
To start fullscreen, run `nix run .#nested -- --fullscreen` or, after installation, `atowm-nested --fullscreen`.

## Install on NixOS

Add the [atowm flake input](../README.md#install) and include the following module in your `nixosSystem` configuration.

```nix
({ pkgs, ... }: {
  environment.systemPackages = [ atowm.packages.${pkgs.stdenv.hostPlatform.system}.nested ];
})
```

Rebuild and launch **atowm Nested** from GNOME, KDE Plasma or another Wayland desktop. This package leaves your login session and window manager unchanged. To use the other [theme](../atowm/README.md#themes), override it with `theme = "prophecy";`. Themes of your own go in `themePackages`.

## Using the window

Focus the window and press **Super+Return** for a terminal, **Super+N** for a project or **Super+/** for help. Close the window or press **Super+Shift+E** to exit.

Press **Super+Shift+F** to make the whole nested desktop fullscreen. Press it again to return to the window. **Super+F** still toggles fullscreen for the focused app inside Nested. Keyboard help lists the host window controls under **Nested window**.

The [keybinding configuration](../docs/keybindings.md#nested-sessions) also applies to the nested package. If the host reserves a Super shortcut, add **Alt**. For example, **Super+Alt+N** opens the project picker on GNOME. If the host captures a bare **Super** hold, use **Super+Alt+G** to show workspace numbers.

Switch keyboard layouts on the host. The nested desktop and its apps follow the host’s keymap and active layout, including changes made while the window is open.

The window has a title bar in libadwaita’s style, with native window controls. A host that enforces its own decorations draws its own frame.

The session has its own D-Bus and temporary runtime directory. The desktop and its apps use `$XDG_STATE_HOME/atowm-nested` for state, including workspace history. Apps run as your user and share your files, including the optional [wallpaper configuration](../docs/desktop.md#wallpaper).

The host needs `linux-dmabuf`, `wp_viewporter` and `wl_compositor` v4 or newer. Scaling follows `wp_fractional_scale_v1` when available. Otherwise, v6 hosts supply an integer scale and v4–5 hosts use 1×.

## How it works

The package builds Hyprland and Aquamarine, its display library, with [two](hyprland.patch) [patches](aquamarine.patch) and a [window of its own](window.cpp). They pass the host’s scale and keyboard layouts on, draw the title bar and never open a display or input device directly. The first build compiles both.

There is no automated test. Hyprland needs a graphics device, which the Nix build sandbox lacks. After a change, open the window on GNOME or KDE Plasma and check input, resizing, fullscreen, scaling and closing.
