# sway-rewind

Keep a short history of your Sway desktop for later inspection. The recorder
runs locally and works without ATOWM. By default it records only the screen and
cursor. It does no OCR or indexing.

From the repository root, start recording in a Sway session.

```sh
nix run .#sway-rewind -- record
```

In another terminal, choose a **new** directory for the snapshot. Relative and
absolute paths work. Both commands are silent on success and report errors
on stderr.

```sh
nix run .#sway-rewind -- snapshot ./recent
```

Each H.264 MP4 plays on its own and its filename starts with the UTC time of
its first frame. To investigate something you saw, give Codex the path, the
time and the event. To extract the first frame of the latest clip in Bash, run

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
| `--system-audio` | Off | Include playback from the default PipeWire output |

```sh
sway-rewind record --retention 600 --fps 2 --quality 18 --output eDP-1
```

Capture runs `grim` once per frame, so low frame rates work best. Segments
last about five seconds. A snapshot finishes the current segment at the next
frame and copies the complete files with `cp --reflink=auto` while recording
continues. Copies share storage with the buffer where the filesystem supports
reflinks.

## System audio

`--system-audio` needs a running PipeWire session with WirePlumber. One
`pw-record` stream monitors the default playback device across segments and
follows changes to it. Without a playback device it records silence. It never
selects a microphone, and sound routed to other devices is excluded.

Clips gain a stereo AAC track at 48 kHz. If PipeWire stops, the recorder exits
and the service restarts it. Clips recorded before audio is turned off keep
their audio until they expire.

## Storage and privacy

**Screen history and playback may contain sensitive information.** The private
buffer lives in `/var/tmp/sway-rewind-<uid>` (mode `0700`). If `TMPDIR` is set,
it replaces `/var/tmp`. Use the same temporary directory for both commands.
Disk use varies with screen activity, resolution and recording settings.

The recorder removes expired clips as it finishes new ones, except during a
snapshot copy. Clips can survive stopping the recorder and rebooting, but
system cleanup may remove them. Save snapshots outside temporary storage to
keep them.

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
      # systemAudio = true;
    };
  }
];
```

This installs `sway-rewind` and starts a systemd user service with each user's
`sway-session.target`. Custom Sway configs should include
`/etc/sway/config.d/nixos.conf` for NixOS session integration. Use
`systemctl --user stop sway-rewind` to stop recording in the current session.

## Development

The standalone script needs Python 3.12+, grim, FFmpeg with libx264 and GNU
coreutils. Audio also needs `pw-record` and the FFmpeg AAC encoder.
`nix build .#checks.aarch64-linux.sway-rewind` (or `x86_64-linux`) runs the
service command on headless Sway with a private PipeWire session and decodes
the saved clips after rollover.
