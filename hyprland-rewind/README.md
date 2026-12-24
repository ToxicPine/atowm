# hyprland-rewind

Keep a rolling history of Hyprland windows for inspection with FFmpeg, ffprobe or
a script. Each MKV is self-contained. It holds Zstandard-compressed RGB
updates for each window, a timed JSON subtitle track and optionally system
playback. There is no separate index, event log, shell video or composite
desktop track. Ordinary players cannot decode the private window codec.
Use `hyprland-rewind window` or the small [Python reader](window.py) for pixels.

It needs no plugin or change to the Hyprland configuration, and works without
ATOWM. From the repository root, start the recorder in a Hyprland session. It
uses `HYPRLAND_INSTANCE_SIGNATURE` or, if unset, the only running Hyprland
session, narrowed by `WAYLAND_DISPLAY` if that is set. In another terminal,
save the retained clips to a new directory.

```sh
nix run .#hyprland-rewind -- record
nix run .#hyprland-rewind -- snapshot ./recent
```

Both commands are silent on success and report errors on stderr. A live
snapshot closes the current clip at the next sample, then copies the MKVs
unchanged, using reflinks when available. You can also take snapshots after
stopping.

## Inspect a recording

Choose a clip by its UTC filename. Its `START_UTC` tag preserves the same
time if you rename it. Inspect the streams and read the events with their
timestamps.

```bash
clips=(./recent/*.mkv)
clip=${clips[-1]}
ffprobe -v error -show_entries format_tags=START_UTC,REWIND:stream=index,codec_type,codec_name,width,height:stream_tags=title -of compact "$clip"
ffmpeg -v error -i "$clip" -map 0:s:0 -c copy -f srt -
```

For example, extract each notification received during the clip.

```sh
ffmpeg -v error -i "$clip" -map 0:s:0 -c copy -f srt - |
  jq -Rc 'fromjson? | objects | select(.event == "notification") | .value'
```

Find the window's `stream` in the most recent layout or checkpoint at the
desired time. Use its absolute, zero-based stream index, including any audio
track. FFprobe reports the private video codec as `unknown`. This example lists
the sample times and extracts the image displayed at 2.5 seconds for stream 1.

```sh
stream=1
ffprobe -v error -select_streams "$stream" -show_packets -show_entries packet=pts_time,duration_time -of csv "$clip"
nix run .#hyprland-rewind -- window "$clip" "$stream" 2500 > window.ppm
```

The last argument is milliseconds since the start of the clip. The command
writes binary PPM to stdout. A missing stream or a time outside the stream's
lifetime exits with status 1 and a diagnostic on stderr. Follow the window
`id` across resizes to find the new stream. An empty desktop can produce
a clip with just subtitles and optional audio.

For ad-hoc analysis, import [window.py](window.py) with Python 3.14 and PyAV.
It works independently of Hyprland, the recorder and its native extensions.

```sh
PYTHONPATH=hyprland-rewind python - "$clip" "$stream" <<'PY'
import sys
from pathlib import Path
from window import frames

for start, stop, width, height, rgb in frames(Path(sys.argv[1]), int(sys.argv[2])):
    print(start, stop, width, height, len(rgb))
PY
```

## Event and video format

The `REWIND=2` tag identifies this format. Each SubRip cue contains one
UTF-8 JSON object. Process cues in order, applying changes at their start
time in milliseconds relative to the clip. Events at the same instant can
share a timestamp. A cue's end does not undo the change.

| Event | How to apply it |
| --- | --- |
| `checkpoint` | Start with `outputs`, `windows` and the most recent `shell` state, empty if unavailable. |
| `layout` | Replace `outputs` and `windows`. Rectangles use logical desktop coordinates. |
| `shell` | Replace the shell state with `state` on connection or disconnection. |
| `notification` | Read one delivery from `value` with `id`, `source`, `title`, `body` and `urgent`. A replacement reuses the ID. |
| `quiet` | Set Do Not Disturb to the boolean `value`. |
| `network`, `volume`, `battery` | Replace that reading with `value`. |
| `capture` | Replace the `screen`, `mic` and `camera` activity readings together. |

A reading has a `state` of `checking`, `absent`, `failed` or `ready`. A ready
reading also has a `value`. For example, `.shell.capture.screen.value` in a
checkpoint reports whether a screen capture provider is active. A missing
topic means the shell has supplied no reading for it.

Each window has an ID that is stable for its lifetime (Hyprland's `stableId`
as a number), app ID, title, output, focus, floating state, rectangle and stream index. A null stream means no
pixels were available. Hold the last video sample until the next one or until
the layout removes or remaps the window. Moving a window only changes its
coordinates. Stream indices are local to one file.

During a resize, the rectangle follows the window and `"held": true` marks
the last image at its previous size. A clip that starts mid-drag includes
that image. Once the recorder observes at least 350 ms without a size change,
it requests a full-resolution image on the next sample. At the default 1 fps
this can take about two seconds from the last change. The first replacement
is lossless even when video is playing. A different pixel size starts a new
track. Logical and pixel sizes can differ on scaled outputs.

The recorder uses persistent Wayland image-copy sessions. An idle window
can leave a capture pending indefinitely without blocking the other windows.
Layout and focus are sampled at the selected rate. Changes that occur
entirely between samples can be missed. ATOWM timestamps notification
deliveries and status changes independently of the video sampling rate.
The shell can combine successive changes to the same reading within one
GTK main-loop turn. Notifications stay in order, including replacements.
They appear only in the clip where they arrived. Connecting or reconnecting
restores current readings without replaying messages from the inbox.
A desktop without this optional feed still records windows and playback.

### Reading the RGB track directly

Each `V_REWIND/ZSTD` track contains a single checksummed Zstd frame.
Concatenate its packet payloads in timestamp order, or stream them with
FFmpeg. Packet timestamps and durations live in the MKV and use milliseconds.

```sh
ffmpeg -v error -i "$clip" -map "0:$stream" -c copy -f data - | zstd -dc > updates.bin
```

The decompressed bytes use unsigned big-endian integers. Start with width and
height (32 bits each), then read one update per Matroska block.

1. Read the filter (8 bits) and number of changed row ranges (32 bits).
2. For each range, read the first row and row count (32 bits each), then
   `width × row count × 3` bytes of tightly packed, top-down RGB24.
3. Filter 0 stores literal bytes. Filter 1 uses the PNG Up predictor. Keep
   the first row of each range as-is, then add each subsequent byte to the
   reconstructed byte directly above it, modulo 256.
4. Replace these rows in the window image. The first update covers every row.
   Unchanged rows persist. A still window needs no further packets.

Start decoding at the beginning of the track. A block flush makes each
update available immediately while preserving the compression history for
scrolling text. Each clip starts fresh and needs no earlier recording.

## Quality and cost

| Option | Default | Meaning |
| --- | --- | --- |
| `--retention` | `1800` | Seconds of history, rounded up to whole clips |
| `--max-size-mib` | `4096` | Budget for completed MKVs in MiB, keeping at least the newest unexpired clip |
| `--fps` | `1` | Maximum target sampling rate, a positive integer |
| `--quality` | `23` | 0 keeps every captured pixel. 1–51 progressively reduce motion detail. |
| `--output` | All | Restrict window capture to one Hyprland output. All desktop events remain session-wide. |
| `--system-audio` | Off | Include stereo playback from the default PipeWire sink |

Text and controls usually stay at full quality. The recorder looks for
clusters of changing 8×8 tiles with soft colour transitions, guarding sharp
strokes, stable lines and a margin around them. It averages 4×4 blocks at
settings 1–15 and 8×8 blocks at 16–51, with coarser colours at higher
settings. An unchanged repeat refreshes reduced pixels once. Moving photos,
soft text and overlays on video can be misclassified. **Use `--quality 0`
when you need guaranteed RGB fidelity.**

The row predictor and Zstd are lossless. Only the optional motion reduction
changes pixels. A window can be up to 65,535 pixels on either axis and 256 MiB
in RGB24. Clips last up to about 30 seconds. The recorder holds
compressed packets in memory until it knows all the tracks, cutting earlier
for short retention, 32 MiB of updates or rapid resizing. Initial images
do not count toward the update limit, so even a large static desktop can
use a full clip. A normal stop or capture failure saves completed samples.
A crash can lose the open clip.

`--system-audio` uses a single `pw-record` monitor stream across clips.
WirePlumber follows default sink changes. Silence fills gaps when no sink is
available. Audio is 48 kHz stereo Opus. The recorder never selects a microphone.

## Privacy and storage

**A visible window is captured in full, including portions covered by other
windows or extending beyond the selected output.** That covers windows on each
output's active workspace, on an open special workspace, or pinned. Windows on
hidden workspaces, behind another window of their group or below a fullscreen
window are left out, as are the cursor, shell animations, wallpaper and layer
surfaces.

Hyprland's own privacy rules apply. A window with the `no_screen_share` rule,
or any window if the `screencopy` permission is denied, is recorded as the
notice Hyprland supplies in its place. Its title and position still appear in
the layout.

**Notifications, status and optional audio are session-wide even with
`--output`.** ATOWM supplies notification text as received, including messages
suppressed by Do Not Disturb or never displayed. This can include sensitive
content such as login codes. Scrolling and dismissing notifications produce
no events. The feed excludes inbox counts, network names and addresses.

**Recording continues while locked.** App windows behind the lock screen,
notification text and optional playback can still be recorded. The lock surface
itself, including its password prompt, is outside window capture. Recording
does not add a screen capture lamp. Stop the recorder before a private session.

History lives in `/var/tmp/hyprland-rewind-<uid>` with mode `0700`. If set,
`TMPDIR` replaces `/var/tmp`. Use the same temporary directory for both
commands. After each publication the recorder removes expired clips, then
drops the oldest MKVs until the budget fits. A single oversized newest clip
is kept. Pruning waits while a snapshot is copied. The budget excludes
snapshots and the open clip. High motion can shorten history.
History can survive stopping and rebooting. Save snapshots outside temporary
storage to keep them.

## Effect on an idle desktop

Asking Hyprland for a window's image after half a second of quiet makes it
repaint the whole monitor. The recorder therefore leaves one request waiting
for each window. Hyprland answers it the next time that monitor repaints for
its own reasons, which tells the recorder to fetch a current image. A still
desktop is left alone, apart from one refresh every 10 seconds in case an
answer went missing.

- Hyprland sends a `screencast` event for every image. A bar that redraws for
  each one repaints the monitor and so causes the next image. Have it ignore
  captures shorter than a second, as ATOWM does.
- With `render:direct_scanout` on, a waiting request keeps a fullscreen window
  from being scanned out directly. The option is off by default.

## Optional NixOS service

Add the module to a system with Hyprland already configured. With the repository
as a flake input named `atowm`, include the following in `nixosSystem`.

```nix
modules = [
  atowm.nixosModules.hyprland-rewind
  {
    services.hyprland-rewind = {
      enable = true;
      retention = 600;
      maxSizeMiB = 2048;
      fps = 2;
      quality = 18;
      output = "eDP-1"; # Omit for all outputs.
      # systemAudio = true;
    };
  }
];
```

This installs `hyprland-rewind` and starts a systemd user service with
`graphical-session.target`. The service is skipped in other desktops, which it
recognises by the missing `HYPRLAND_INSTANCE_SIGNATURE`. ATOWM starts that
target, as do sessions managed by `uwsm` (`programs.hyprland.withUWSM`). Plain
Hyprland does not. Use `systemctl --user stop hyprland-rewind` to stop
recording in the current session.

## Development

The Nix package uses Python 3.14, PyAV, FFmpeg, libwayland and the staging foreign
toplevel list, image capture source and image copy capture protocols.

Hyprland needs a graphics device, which the Nix build sandbox lacks. The Linux
check covers session selection and the window list against replies in
Hyprland's format. It then records synthetic windows, compares decoded RGB with
the originals, and checks FFmpeg packet extraction, storage, desktop events and
audio from a private PipeWire session.

```sh
nix build .#checks.aarch64-linux.hyprland-rewind
```

Substitute `x86_64-linux` on x86-64. After changing [capture.c](capture.c),
also record a running Hyprland session and compare a window with `grim`.
