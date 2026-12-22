#!/usr/bin/env python3
"""Keep a rolling screen recording on Sway."""

import argparse
import fcntl
import os
import select
import shutil
import signal
import stat
import subprocess
import sys
import time
from collections.abc import Generator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from itertools import batched
from pathlib import Path

BUFFER = Path(os.environ.get("TMPDIR") or "/var/tmp") / f"sway-rewind-{os.getuid()}"
FLUSH = BUFFER / "flush"
RATE = 48000
TIMESCALE = 1_000_000  # MP4 video ticks per second during audio capture.
SAMPLE_BYTES = 4  # Stereo signed 16-bit PCM.
FFMPEG = ["ffmpeg", "-loglevel", "error", "-nostdin", "-y"]


def prune(retention: int) -> None:
    # A slow snapshot may defer deletion, but must never stall capture.
    with (BUFFER / "readers").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        cutoff = time.time() - retention
        for path in BUFFER.glob("*.mp4"):
            if path.stat().st_mtime <= cutoff:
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
    with subprocess.Popen(command, stdout=subprocess.PIPE, env=env) as process:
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
            raise SystemExit("PipeWire playback capture stopped")
        pcm.extend(chunk)


def mux(video: Path, pcm: bytearray, frames: int, destination: Path) -> None:
    # If grim fell behind, spread the frames over the time actually captured.
    ticks = round(len(pcm) * TIMESCALE / SAMPLE_BYTES / RATE / frames)
    subprocess.run([
        *FFMPEG, "-i", str(video), "-f", "s16le", "-ar", str(RATE), "-ac", "2", "-i", "-",
        "-c:v", "copy", "-bsf:v", f"setts=ts=N*{ticks}:duration={ticks}",
        "-c:a", "aac", "-f", "mp4", str(destination),
    ], input=pcm, check=True)
    video.unlink()


def record(args: argparse.Namespace) -> None:
    capture = ["grim", "-c", "-t", "ppm"]
    if args.output:
        capture.extend(["-o", args.output])
    partial = BUFFER / "current.part"
    video = BUFFER / "video.part" if args.system_audio else partial
    encode = [
        *FFMPEG,
        "-f", "image2pipe", "-framerate", str(args.fps), "-c:v", "ppm", "-i", "-",
        "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-pix_fmt", "yuv420p",
        "-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency", "-crf", str(args.quality),
        *(["-video_track_timescale", str(TIMESCALE)] if args.system_audio else []),
        "-f", "mp4", str(video),
    ]
    with (BUFFER / "writer").open("a") as writer:
        try:
            fcntl.flock(writer, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("sway-rewind is already recording") from None
        prune(args.retention)
        with playback(args.system_audio) as audio:
            next_frame = time.monotonic()
            seconds = min(5, args.retention)
            while True:
                name = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ.mp4")
                start = next_frame
                pcm = bytearray()
                with subprocess.Popen(encode, stdin=subprocess.PIPE) as encoder:
                    frames = 0
                    while frames < seconds * args.fps:
                        frames += 1
                        subprocess.run([*capture, "-"], stdout=encoder.stdin, check=True)
                        next_frame = max(next_frame + 1 / args.fps, time.monotonic())
                        if audio is not None:
                            collect(audio, pcm, next_frame, next_frame - start)
                        time.sleep(max(0, next_frame - time.monotonic()))
                        if next_frame - start >= seconds or FLUSH.exists():
                            break
                if encoder.returncode:
                    raise SystemExit("FFmpeg failed to encode the segment")
                if audio is not None:
                    collect(audio, pcm, next_frame, next_frame - start, final=True)
                    mux(video, pcm, frames, partial)
                partial.rename(BUFFER / name)
                prune(args.retention)
                FLUSH.unlink(missing_ok=True)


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
    if destination.exists():
        raise SystemExit(f"Destination already exists: {destination}")
    flush()
    with (BUFFER / "readers").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH)
        segments = sorted(BUFFER.glob("*.mp4"))
        if not segments:
            raise SystemExit("No recorded segments")
        destination.mkdir()
        try:
            for batch in batched(segments, 512):
                subprocess.run(["cp", "--reflink=auto", "--", *batch, destination], check=True)
        except BaseException:
            shutil.rmtree(destination)
            raise


def main() -> None:
    parser = argparse.ArgumentParser(prog="sway-rewind", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("record", help="continuously capture the screen")
    run.add_argument("--retention", type=int, default=1800, help="seconds to keep (default 1800)")
    run.add_argument("--fps", type=int, default=1, help="frames per second (default 1)")
    run.add_argument("--quality", type=int, default=23, help="H.264 CRF, 0–51, lower is better (default 23)")
    run.add_argument("--output", help="Sway output name (default all outputs together)")
    run.add_argument(
        "--system-audio", action="store_true", help="include playback from the default PipeWire sink",
    )
    save = commands.add_parser("snapshot", help="copy recent video to a new directory")
    save.add_argument("destination", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        BUFFER.mkdir(mode=0o700, exist_ok=True)
        # The temporary directory is shared. Never follow a pre-planted link.
        info = BUFFER.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise SystemExit(f"Unsafe buffer directory: {BUFFER}")
        if args.command == "record":
            if args.retention < 1 or args.fps < 1 or not 0 <= args.quality <= 51:
                run.error("retention and fps must be positive and quality must be 0–51")
            signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
            record(args)
        else:
            snapshot(args.destination)
    except (OSError, subprocess.CalledProcessError) as error:
        raise SystemExit(str(error)) from error
    except KeyboardInterrupt:
        raise SystemExit(130) from None


if __name__ == "__main__":
    main()
