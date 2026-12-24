# hyprland-rewind

Keep a rolling history of Hyprland windows for inspection with FFmpeg, ffprobe
or a script. This is [sway-rewind](../sway-rewind) with one file swapped:
[compositor.py](compositor.py) finds the session and lists its windows. The
commands, options, limits, codec and clips are the same, so its guide covers
[inspecting a recording](../sway-rewind/README.md#inspect-a-recording), the
[format](../sway-rewind/README.md#event-and-video-format) and
[quality and cost](../sway-rewind/README.md#quality-and-cost).

From the repository root, start the recorder in a Hyprland session. In another
terminal, save the retained clips to a new directory.

```sh
nix run .#hyprland-rewind -- record
nix run .#hyprland-rewind -- snapshot ./recent
```

It needs no plugin or change to the Hyprland configuration, and works without
ATOWM. It uses `HYPRLAND_INSTANCE_SIGNATURE` or, if unset, the only running
Hyprland session, narrowed by `WAYLAND_DISPLAY` if that is set. History lives
in `/var/tmp/hyprland-rewind-<uid>`. The window `id` in a layout is Hyprland's
`stableId` as a number. Clips carry the `SWAY_REWIND=2` tag, and either tool's
`window` command reads both.

## Which windows are recorded

Windows on each output's active workspace, on an open special workspace, or
pinned are captured in full. Windows on hidden workspaces, behind another
window of their group or below a fullscreen window are not.

Hyprland's own privacy rules apply. A window with the `no_screen_share` rule,
or any window if the `screencopy` permission is denied, is recorded as the
notice Hyprland supplies in its place. Its title and position still appear in
the layout.

As with sway-rewind, **recording continues while locked**, and notifications,
status and optional audio are session-wide. Read
[Privacy and storage](../sway-rewind/README.md#privacy-and-storage) first.

## Effect on an idle desktop

Asking Hyprland for a window's image after half a second of quiet makes it
repaint the whole monitor. The recorder therefore leaves one request waiting
for each window. Hyprland answers it the next time that monitor repaints for
its own reasons, which tells the recorder to fetch a current image. A still
desktop is left alone, apart from one refresh every 10 seconds in case an
answer went missing.

- Hyprland sends a `screencast` event for every image. A bar that redraws for
  each one repaints the monitor and so causes the next image. Have it ignore
  captures shorter than a second, as ATOWM does. Its screen capture light stays
  off while this records, as with sway-rewind.
- With `render:direct_scanout` on, a waiting request keeps a fullscreen window
  from being scanned out directly. The option is off by default.

## Optional NixOS service

Add the module to a system with Hyprland already configured. With the
repository as a flake input named `atowm`, include the following in
`nixosSystem`. The options match those of
[`services.sway-rewind`](../sway-rewind/README.md#optional-nixos-service).

```nix
modules = [
  atowm.nixosModules.hyprland-rewind
  { services.hyprland-rewind.enable = true; }
];
```

This installs `hyprland-rewind` and starts a systemd user service with
`graphical-session.target`. The service is skipped in other desktops, which it
recognises by the missing `HYPRLAND_INSTANCE_SIGNATURE`. Hyprland passes that
variable to systemd but does not start the target itself. Sessions managed by
`uwsm` (`programs.hyprland.withUWSM`) do. Use
`systemctl --user stop hyprland-rewind` to stop recording in the current
session.

## Development

Hyprland needs a graphics device, which the Nix build sandbox lacks. The check
covers the module, session selection and window list against replies in
Hyprland's format. The [sway-rewind check](../sway-rewind/README.md#development)
covers capture, encoding and storage.

```sh
nix build .#checks.aarch64-linux.hyprland-rewind
```

Substitute `x86_64-linux` on x86-64. After changing capture, also record a
running Hyprland session and compare a window with `grim`.
