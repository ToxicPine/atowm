# sway-rewind

Keep a short history of your Sway desktop for later inspection. The recorder
runs locally and works without ATOWM. It records the screen and cursor without
audio. It does no OCR or indexing.

From the repository root, start recording in a Sway session.

```sh
nix run .#sway-rewind -- record
```

In another terminal, save a snapshot to a **new** directory. The command prints
its absolute path. Give that path to Codex along with the time and the event
you want to investigate.

```sh
nix run .#sway-rewind -- snapshot ./recent
```

For example, ask “Which command produced the error I saw around 14:05 UTC?
Inspect the video in ./recent.” Filenames start with the UTC time of the first
frame. Each H.264 MP4 plays on its own. To extract the first frame of the
latest clip in Bash, run

```sh
clips=(./recent/*.mp4)
ffmpeg -i "${clips[-1]}" -frames:v 1 latest.png
```

## Recording options

| Option | Default | Meaning |
| --- | --- | --- |
| `--retention` | `1800` | Seconds of history to keep |
| `--fps` | `1` | Target frames per second, a positive integer |
| `--quality` | `23` | H.264 CRF from 0 to 51. Lower values give higher quality and larger files. |
| `--output` | All outputs together | One name from `swaymsg -t get_outputs`, such as `eDP-1` |

```sh
sway-rewind record --retention 600 --fps 2 --quality 18 --output eDP-1
```

Capture uses `grim` once per frame, so low frame rates work best. The recorder
writes segments of about five seconds or less. A snapshot asks it to finish
the current segment at the next frame boundary and copies complete files with
`cp --reflink=auto`. Recording continues during the copy. On filesystems that
support reflinks, snapshots on the same filesystem share storage until changed.
Elsewhere the command makes ordinary copies.

**Screen history may contain sensitive information.** The private buffer lives
in `$XDG_CACHE_HOME/sway-rewind` (normally `~/.cache/sway-rewind`). Disk use
depends on screen activity, resolution and recording settings. The recorder
removes expired segments after each new segment unless a copy is in progress. Stopping
recording leaves the cache on disk. Snapshots survive rotation and stay until
you delete them.

## Optional NixOS service

Add the module to a system with Sway already configured. With the repository
as a flake input named `atowm`, include the following in `nixosSystem`.

```nix
modules = [
  atowm.nixosModules.sway-rewind
  {
    services.sway-rewind = {
      enable = true;
      retention = 600;
      fps = 2;
      quality = 18;
      output = "eDP-1"; # Omit for all outputs.
    };
  }
];
```

This installs `sway-rewind` and starts a systemd user service for each user's
`sway-session.target`. Custom Sway configs should include
`/etc/sway/config.d/nixos.conf` for NixOS session integration. Use
`systemctl --user stop sway-rewind` to stop recording in the current session.

## Development

The standalone script needs Python 3.12+, grim, FFmpeg with libx264 and GNU
coreutils. Run `nix build .#checks.aarch64-linux.sway-rewind` (or substitute
`x86_64-linux`) to test the service command on two headless Sway outputs and
decode the saved clips after rollover.
