#!/usr/bin/env python3
"""Record the visible windows and events of a Sway session into rolling MKVs."""

import argparse
import fcntl
import json
import os
import select
import shutil
import signal
import stat
import struct
import subprocess
import sys
import time
from collections.abc import Generator, Set
from contextlib import closing, contextmanager, suppress
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from itertools import batched
from pathlib import Path
from typing import BinaryIO

from compression import zstd

# The packaged interpreter runs isolated from user site-packages.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import capture
import tiles
from atowm_common import sway
from atowm_common.events import Reader, event_path
from matroska import Muxer, Packet

BUFFER = Path(os.environ.get("TMPDIR") or "/var/tmp") / f"sway-rewind-{os.getuid()}"
FLUSH = BUFFER / "flush"
RATE = 48000
STAMP = "%Y%m%dT%H%M%S.%fZ"
UPDATE_LIMIT = 32 << 20
SAMPLE_BYTES = 4  # Stereo signed 16-bit PCM.
Image = tuple[int, int, bytes]


def prune(retention: int, budget: int) -> None:
    with (BUFFER / "readers").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        cutoff = time.time() - retention
        clips = []
        for path in BUFFER.iterdir():
            if path.suffix not in (".mkv", ".mp4"):
                continue
            info = path.stat()
            if info.st_mtime <= cutoff:
                path.unlink()
            elif path.suffix == ".mkv":
                clips.append((info.st_mtime_ns, path, info.st_size))
        # Keep a contiguous recent history. Never discard the only fresh clip
        # just because a single image exceeded the configured budget.
        for index, (_, path, size) in enumerate(sorted(clips, reverse=True)):
            budget -= size
            if index and budget < 0:
                path.unlink()


@contextmanager
def playback(enabled: bool) -> Generator[int | None]:
    if not enabled:
        yield None
        return

    # WirePlumber links the stream to the default sink's monitor and follows
    # sink changes. Without a sink the stream waits unlinked.
    command = [
        "pw-record", "--raw", "--rate", str(RATE), "--channels", "2", "--format", "s16",
        "--latency", "20ms", "--properties",
        "{ stream.capture.sink=true node.dont-move=true node.linger=true node.always-process=true }", "-",
    ]
    # An inherited target could point the stream at a microphone instead.
    env = os.environ.copy()
    env.pop("PIPEWIRE_NODE", None)
    env.pop("PIPEWIRE_PROPS", None)
    with subprocess.Popen(command, stdout=subprocess.PIPE, env=env, process_group=0) as process:
        assert process.stdout is not None
        try:
            # Buffer a second of PCM during slow frame grabs and segment cuts.
            if hasattr(fcntl, "F_SETPIPE_SZ"):
                with suppress(OSError):  # The kernel may cap pipe growth.
                    fcntl.fcntl(process.stdout, fcntl.F_SETPIPE_SZ, RATE * SAMPLE_BYTES)
            # Let the graph link before the video clock starts, but never
            # hold up screen recording for a missing sink.
            select.select([process.stdout], [], [], 0.1)
            yield process.stdout.fileno()
        finally:
            process.terminate()


def collect(fd: int, pcm: bytearray, deadline: float, duration: float, *, final: bool = False) -> None:
    # One stream spans every clip, so samples past this frame stay in the
    # pipe for the next one. PipeWire delivers blocks independently of the
    # frame clock. Tolerate 100 ms of jitter within a clip and wait one more
    # block at a cut, then fill what is still missing with silence.
    offset = len(pcm)
    if final:
        deadline += 0.025
    size = round(duration * RATE) * SAMPLE_BYTES
    while len(pcm) < size:
        timeout = max(0, deadline - time.monotonic())
        if not select.select([fd], [], [], timeout)[0]:
            # The silence goes first in case a sink appeared during the frame.
            missing = size - len(pcm)
            if final or missing > RATE * SAMPLE_BYTES // 10:
                pcm[offset:offset] = bytes(missing)
            break
        chunk = os.read(fd, size - len(pcm))
        if not chunk:
            raise OSError("PipeWire playback capture stopped")
        pcm.extend(chunk)


def desktop(output: str | None) -> tuple[dict, dict[str, dict]]:
    """Map visible Sway nodes to Wayland handles. Geometry is in logical pixels."""
    outputs = {}
    windows = {}
    for screen in sway.query("get_tree")["nodes"]:
        name = screen["name"]
        workspace = screen.get("current_workspace")
        if not workspace or (output and name != output):
            continue
        outputs[name] = {"workspace": workspace, "rect": screen["rect"]}
        for window in sway.windows(screen):
            if not window.get("visible"):
                continue
            rect, inner = window["rect"], window["window_rect"]
            identifier = window.get("foreign_toplevel_identifier")
            windows[identifier or f"unavailable-{window['id']}"] = {
                "id": window["id"], "app": window.get("app_id"), "title": window.get("name"),
                "output": name, "focused": window["focused"], "floating": window["type"] == "floating_con",
                "rect": {**inner, "x": rect["x"] + inner["x"], "y": rect["y"] + inner["y"]},
            }
    if not outputs:
        raise OSError(f"No active Sway output: {output or 'any'}")
    return outputs, windows


def grab(windows: dict[str, dict]) -> tuple[dict[str, Image | None], set[str]]:
    """Return changed images and the windows still showing pre-resize pixels."""
    return capture.grab({key: (w["rect"]["width"], w["rect"]["height"]) for key, w in windows.items()})


def filter_previews(event: dict, output: str) -> None:
    """Filter both snapshots and page changes before storing any preview text."""

    def local(cards: list[dict]) -> list[dict]:
        return [card for card in cards if card.get("output") == output]

    if event["event"] == "notifications":
        event["value"] = local(event["value"])
    elif event["event"] == "shell" and "notifications" in event["state"]:
        state = event["state"]
        state["notifications"] = local(state["notifications"])


class Track:
    """A sparse, independently decodable RGB stream for one window size."""

    def __init__(self, mux: Muxer, window: dict, image: Image, quality: int) -> None:
        self.width, self.height, _ = image
        if max(self.width, self.height) > 65535 or len(image[2]) > 256 << 20:
            raise ValueError("Window exceeds the RGB track size limit")
        title = f"Window {window['id']} · {window['app'] or 'unknown'}"
        self.index = mux.window(title, self.width, self.height)
        self.quality = quality
        self.previous: bytes | None = None
        self.decoded: bytes | None = None
        self.first = 0
        self.last: Packet | None = None
        self.encoder = zstd.ZstdCompressor(options={
            zstd.CompressionParameter.window_log: min(27, max(20, (self.width * self.height * 6).bit_length())),
            zstd.CompressionParameter.enable_long_distance_matching: 1,
            zstd.CompressionParameter.checksum_flag: 1,
        })

    def encode(self, pts: int, raw: bytes, reference: bytes | None) -> Generator[Packet]:
        pixels = raw
        if self.quality and reference is not None:
            pixels = tiles.reduce(self.width, self.height, raw, reference, self.quality) or raw
        # Compare with what the reader actually saw, including any reduced
        # regions. Otherwise a paused movie could remain coarse indefinitely.
        if self.decoded is None:
            runs = [(0, self.height)]
            header = struct.pack(">II", self.width, self.height)
        else:
            runs = tiles.bands(self.width, self.height, pixels, self.decoded)
            header = b""
        self.decoded = pixels
        if not runs:
            return
        stride = self.width * 3
        rgb = memoryview(pixels)
        # Text compresses well as literal rows. Photos benefit from prediction
        # even with --quality 0, where there is no lossy reduction.
        predict = pixels is not raw or tiles.photographic(raw)
        chunks = [self.encoder.compress(header + struct.pack(">BI", predict, len(runs)))]
        for top, count in runs:
            chunks.append(self.encoder.compress(struct.pack(">II", top, count)))
            rows = rgb[top * stride:(top + count) * stride]
            chunks.append(self.encoder.compress(tiles.up_filter(stride, rows) if predict else rows))
        # One flush per MKV block keeps Zstd history across scrolls. The last
        # block also carries the end marker and checksum for the whole track.
        chunks.append(self.encoder.flush(zstd.ZstdCompressor.FLUSH_BLOCK))
        packet = Packet(self.index, pts, b"".join(chunks))
        if self.last is not None:
            self.last.duration = pts - self.last.pts
            packet.reference = self.last.pts
        self.last = packet
        yield packet

    def sample(self, pts: int, raw: bytes, *, exact: bool) -> Generator[Packet]:
        previous = self.previous
        if previous is None:
            self.first = pts
            self.previous = raw
            if exact:
                yield from self.encode(pts, raw, None)
            return
        same = raw == previous
        if not same:
            self.previous = raw
        # One-sample lookahead avoids a huge full-quality first video frame.
        if self.last is None:
            yield from self.encode(self.first, previous, None if same or exact else raw)
        if not same:
            yield from self.encode(pts, raw, None if exact else previous)
        elif self.decoded is not previous:
            yield from self.encode(pts, previous, None)

    def finish(self, end: int) -> Generator[Packet]:
        if self.last is None:
            yield from self.encode(self.first, self.previous, None)
        self.last.duration = max(1, end - self.last.pts)
        self.last.data += self.encoder.flush()


class Clip:
    """Delay muxing until all tracks have been discovered."""

    def __init__(self, file: BinaryIO, stamp: datetime, args: argparse.Namespace) -> None:
        self.mux = Muxer(file, stamp.isoformat())
        self.quality = args.quality
        self.tracks: dict[str, Track] = {}
        self.events: list[tuple[int, dict]] = []
        self.layout: dict = {}
        self.retired_pixels = self.delta_bytes = 0
        self.audio = None
        self.samples = 0
        if args.system_audio:
            import av

            codec = av.CodecContext.create("libopus", "w")
            codec.sample_rate, codec.time_base = RATE, Fraction(1, RATE)
            codec.format, codec.layout = "s16", "stereo"
            codec.bit_rate, codec.options = 64000, {"compression_level": "3"}
            codec.open()
            self.audio = codec
            self.delay = int.from_bytes(codec.extradata[10:12], "little")  # OpusHead pre-skip
            self.audio_index = self.mux.opus(codec.extradata, round(self.delay * 1e9 / RATE))

    def sound(self, pcm: memoryview | None) -> None:
        if not self.audio:
            return
        frame = None
        if pcm is not None:
            if not pcm:
                return
            import av

            frame = av.AudioFrame(format="s16", layout="stereo", samples=len(pcm) // SAMPLE_BYTES)
            frame.planes[0].update(pcm)
            frame.sample_rate, frame.pts, frame.time_base = RATE, self.samples, Fraction(1, RATE)
            self.samples += frame.samples
        for packet in self.audio.encode(frame):
            pts = round((packet.pts + self.delay) * 1000 / RATE)
            padding = self.audio.frame_size - packet.duration
            self.mux.packets.append(Packet(
                self.audio_index, pts, bytes(packet), padding_ns=round(padding * 1e9 / RATE),
            ))

    def video(self, packets: Generator[Packet]) -> None:
        for packet in packets:
            # A static desktop must never force another keyframe just because
            # its first image is large. Bound updates and churn independently.
            if packet.reference is not None:
                self.delta_bytes += len(packet.data)
            self.mux.packets.append(packet)

    def full(self) -> bool:
        return self.delta_bytes >= UPDATE_LIMIT or self.retired_pixels >= 24_000_000

    def sample(
        self, pts: int, outputs: dict, windows: dict, images: dict[str, Image], shell: dict,
        *, previously_held: Set[str] = frozenset(),
    ) -> None:
        for key, track in list(self.tracks.items()):
            if key not in images or images[key][:2] != (track.width, track.height):
                self.retired_pixels += track.width * track.height
                self.video(track.finish(pts))
                del self.tracks[key]
        for key, window in windows.items():
            window["stream"] = None
            if key not in images:
                continue
            image = images[key]
            if key not in self.tracks:
                self.tracks[key] = Track(self.mux, window, image, self.quality)
            track = self.tracks[key]
            window["stream"] = track.index
            # A held image can also be the first sample of a new clip. Keep
            # it independently readable and refresh exactly after the drag.
            held = window.get("held", False)
            if not held or track.previous is None:
                self.video(track.sample(pts, image[2], exact=held or key in previously_held))
        layout = {"outputs": outputs, "windows": list(windows.values())}
        if not self.events:
            self.events.append((0, {"event": "checkpoint", "shell": shell.copy(), **layout}))
        elif layout != self.layout:
            self.events.append((pts, {"event": "layout", **layout}))
        self.layout = layout

    def finish(self, end: int) -> None:
        for track in self.tracks.values():
            self.video(track.finish(end))
        self.tracks.clear()
        self.sound(None)
        subs = self.mux.track(17, "S_TEXT/UTF8", "Desktop events (JSON)")
        for i, (pts, event) in enumerate(self.events):
            until = self.events[i + 1][0] if i + 1 < len(self.events) else end
            payload = json.dumps(event, ensure_ascii=False, separators=(",", ":")).encode()
            self.mux.packets.append(Packet(subs, pts, payload, max(1, until - pts)))
        self.mux.finish(end)


def record(args: argparse.Namespace) -> None:
    with (BUFFER / "writer").open("a") as writer:
        try:
            fcntl.flock(writer, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("sway-rewind is already recording") from None
        if not (directory := os.getenv("XDG_RUNTIME_DIR")):
            raise ValueError("XDG_RUNTIME_DIR is not set")
        runtime = Path(directory)
        path = os.getenv("SWAYSOCK")
        if not path:
            # Services can inherit WAYLAND_DISPLAY without SWAYSOCK. Never
            # guess which session to record if several compositors are running.
            sockets = [p for p in runtime.glob("sway-ipc.*.sock") if p.is_socket()]
            if len(sockets) != 1:
                raise ValueError(f"Found {len(sockets)} Sway sockets. Set SWAYSOCK to select a session")
            path = str(sockets[0])
        sway.use(path)
        partial = BUFFER / "current.mkv.part"
        partial.unlink(missing_ok=True)
        prune(args.retention, args.max_size_mib << 20)
        events = event_path(runtime, os.getenv("WAYLAND_DISPLAY", "wayland-0"))
        with playback(args.system_audio) as audio, closing(Reader(events)) as shell:
            capture_loop(args, audio, partial, shell)


def capture_loop(args: argparse.Namespace, audio: int | None, partial: Path, shell: Reader) -> None:
    state: dict = {}
    stopping = False

    def stop(*_: object) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    seconds = min(30, args.retention)
    deadline = time.monotonic()
    images: dict[str, Image] = {}
    held: set[str] = set()
    while not stopping:
        start = deadline
        # The previous mux may have taken time. Audio and sample deadlines
        # continue from the previous cut, so keep the UTC tag on that clock.
        stamp = datetime.now(UTC) - timedelta(seconds=time.monotonic() - start)
        pcm = bytearray()
        failure = None
        with partial.open("wb") as file:
            clip = Clip(file, stamp, args)
            while True:
                shell.connect()
                now = time.monotonic()
                elapsed = now - start
                if clip.events and abs((datetime.now(UTC) - stamp).total_seconds() - elapsed) > 1:
                    break
                try:
                    outputs, windows = desktop(args.output)
                    changed, holding = grab(windows)
                except (ValueError, OSError, subprocess.TimeoutExpired) as error:
                    if not clip.events:
                        raise
                    failure = error
                    break
                for key in holding:
                    windows[key]["held"] = True
                images = {
                    key: image for key in windows
                    if (image := changed.get(key, images.get(key))) is not None
                }
                pts = round(elapsed * 1000) if clip.events else 0
                clip.sample(pts, outputs, windows, images, state, previously_held=held)
                held = holding
                deadline = max(deadline + 1 / args.fps, time.monotonic())
                duration = deadline - start
                cut = duration >= seconds or clip.full()
                if audio is not None:
                    try:
                        collect(audio, pcm, deadline, duration, final=cut)
                    except OSError as error:
                        failure = error
                    clip.sound(memoryview(pcm)[clip.samples * SAMPLE_BYTES:])
                time.sleep(max(0, deadline - time.monotonic()))
                for when, event in shell.updates():
                    if args.output:
                        filter_previews(event, args.output)
                    if event["event"] == "shell":
                        state = event["state"].copy()
                    else:
                        state[event["event"]] = event["value"]
                    offset = min(round(duration * 1000) - 1, round((when - start) * 1000))
                    clip.events.append((max(pts, offset), event))
                if failure or stopping or cut or FLUSH.exists():
                    break
            duration = deadline - start
            if audio is not None:
                if not failure:
                    try:
                        collect(audio, pcm, deadline, duration, final=True)
                    except OSError as error:
                        failure = error
                if failure:
                    pcm.extend(bytes(round(duration * RATE) * SAMPLE_BYTES - len(pcm)))
                clip.sound(memoryview(pcm)[clip.samples * SAMPLE_BYTES:])
            clip.finish(max(1, round(duration * 1000)))
        partial.rename(BUFFER / (stamp.strftime(STAMP) + ".mkv"))
        prune(args.retention, args.max_size_mib << 20)
        FLUSH.unlink(missing_ok=True)
        if failure and not stopping:
            raise failure


def flush() -> None:
    # A stopped recorder leaves its completed clips available for snapshots.
    with (BUFFER / "writer").open("a") as writer:
        try:
            fcntl.flock(writer, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            FLUSH.touch()
            deadline = time.monotonic() + 5
            while FLUSH.exists():
                if time.monotonic() >= deadline:
                    raise SystemExit("Recorder did not finish the current segment")
                time.sleep(0.025)


def snapshot(destination: Path) -> None:
    if destination.exists() or destination.is_symlink():
        raise SystemExit(f"Destination already exists: {destination}")
    flush()
    with (BUFFER / "readers").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH)
        segments = sorted(BUFFER.glob("*.mkv"))
        if not segments:
            raise SystemExit("No recorded segments")
        destination.mkdir()
        try:
            for group in batched(segments, 256):
                subprocess.run(["cp", "--reflink=auto", "--", *group, destination], check=True)
        except BaseException:
            shutil.rmtree(destination)
            raise


def main() -> None:
    parser = argparse.ArgumentParser(prog="sway-rewind", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("record", help="record visible Sway windows and events")
    run.add_argument("--retention", type=int, default=1800, help="seconds to keep (default 1800)")
    run.add_argument("--max-size-mib", type=int, default=4096,
                     help="rolling MKV budget in MiB, always keeping the newest clip (default 4096)")
    run.add_argument("--fps", type=int, default=1, help="frames per second (default 1)")
    run.add_argument("--quality", type=int, default=23, help=(
        "0 keeps every pixel, 1–51 compress motion at reduced detail "
        "(lower is clearer, default 23)"
    ))
    run.add_argument("--output", help="Sway output name (default all outputs)")
    run.add_argument(
        "--system-audio", action="store_true", help="include playback from the default PipeWire sink",
    )
    save = commands.add_parser("snapshot", help="copy recent MKVs to a new directory")
    save.add_argument("destination", type=Path)
    extract = commands.add_parser("window", help="write one window sample from an MKV as PPM on stdout")
    extract.add_argument("clip", type=Path)
    extract.add_argument("stream", type=int, help="absolute stream index from a layout cue")
    extract.add_argument("ms", type=int, help="milliseconds from the start of the clip")
    args = parser.parse_args()
    os.umask(0o077)
    # Screen-only capture and snapshot copies never need to load FFmpeg.
    errors = (OSError, ValueError, EOFError, struct.error, zstd.ZstdError, subprocess.SubprocessError)
    if args.command == "window" or (args.command == "record" and args.system_audio):
        import av

        errors += (av.FFmpegError,)
    try:
        if args.command == "window":
            from window import ppm

            sys.stdout.buffer.write(ppm(args.clip, args.stream, args.ms))
            return
        BUFFER.mkdir(mode=0o700, exist_ok=True)
        # The temporary directory is shared. Never follow a pre-planted link.
        info = BUFFER.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise SystemExit(f"Unsafe buffer directory: {BUFFER}")
        if args.command == "record":
            if args.max_size_mib < 1:
                run.error("max-size-mib must be positive")
            if args.retention < 1 or args.fps < 1 or not 0 <= args.quality <= 51:
                run.error("retention and fps must be positive and quality must be 0–51")
            record(args)
        else:
            snapshot(args.destination)
    except errors as error:
        raise SystemExit(str(error)) from error
    except KeyboardInterrupt:
        raise SystemExit(130) from None


if __name__ == "__main__":
    main()
