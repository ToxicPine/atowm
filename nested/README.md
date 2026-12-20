# atowm in a window

Run this from the repository root in a Linux Wayland session.

```sh
nix run ./nested
```

Focus the window and press **Super+Shift+N** for a terminal at Home or **Super+N** for the project picker. **Super+/** shows the shortcuts. The host may intercept some combinations. Close the window or press **Super+Shift+E** to end the nested session.

The session uses a private runtime directory and D-Bus session. Its history lives under `$XDG_STATE_HOME/atowm-nested` (by default `~/.local/state/atowm-nested`). Apps still run as your user and share your files.

## Window and scale

The launcher reuses [atowm’s Sway build](../python/nix/sway) and adds one Wayland window. KWin can draw its titlebar. On GNOME, libdecor draws it. Dragging an edge immediately fits the previous frame to the new bounds while Sway redraws at the host’s requested pixel density.

The host needs `wp_viewporter` and Wayland compositor version 4 or later. Fractional scaling uses `wp_fractional_scale_v1`. Without it, the window follows integer surface scale on version 6 or defaults to 100% on older hosts. X11 hosts are unsupported.

## Build and test

```sh
nix build ./nested
./result/bin/atowm-nested
nix flake check ./nested -L
```

The flake exports `packages.<system>.default` and a development shell for x86-64 and ARM64 Linux. The checks start KWin and GNOME Shell on private virtual monitors, switch between 100%, 125% and 150%, resize the window, and close it through the host. They compare Sway’s output with the viewport and buffers sent to the host.
