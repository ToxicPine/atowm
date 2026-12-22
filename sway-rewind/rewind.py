#!/usr/bin/env python3
"""Keep a rolling screen recording on Sway."""

import argparse
import fcntl
import os
import shutil
import subprocess
import time
from datetime import UTC, datetime
from itertools import batched
from pathlib import Path

BUFFER = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "sway-rewind"
FLUSH = BUFFER / "flush"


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


def record(args: argparse.Namespace) -> None:
    capture = ["grim", "-c", "-t", "ppm"]
    if args.output:
        capture.extend(["-o", args.output])
    partial = BUFFER / "current.part"
    encode = [
        "ffmpeg", "-loglevel", "error", "-nostdin", "-y",
        "-f", "image2pipe", "-framerate", str(args.fps), "-c:v", "ppm", "-i", "-",
        "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-pix_fmt", "yuv420p",
        "-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency", "-crf", str(args.quality),
        "-f", "mp4", str(partial),
    ]
    with (BUFFER / "writer").open("a") as writer:
        try:
            fcntl.flock(writer, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("sway-rewind is already recording") from None
        prune(args.retention)
        next_frame = time.monotonic()
        seconds = min(5, args.retention)
        while True:
            name = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ.mp4")
            end = next_frame + seconds
            with subprocess.Popen(encode, stdin=subprocess.PIPE) as encoder:
                for _ in range(seconds * args.fps):
                    subprocess.run([*capture, "-"], stdout=encoder.stdin, check=True)
                    next_frame = max(next_frame + 1 / args.fps, time.monotonic())
                    time.sleep(max(0, next_frame - time.monotonic()))
                    if next_frame >= end or FLUSH.exists():
                        break
            if encoder.returncode:
                raise SystemExit("FFmpeg failed to encode the segment")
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
    print(destination.resolve())


def main() -> None:
    parser = argparse.ArgumentParser(prog="sway-rewind", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("record", help="continuously capture the screen")
    run.add_argument("--retention", type=int, default=1800, help="seconds to keep (default 1800)")
    run.add_argument("--fps", type=int, default=1, help="frames per second (default 1)")
    run.add_argument("--quality", type=int, default=23, help="H.264 CRF, 0–51, lower is better (default 23)")
    run.add_argument("--output", help="Sway output name (default all outputs together)")
    save = commands.add_parser("snapshot", help="copy recent video to a new directory")
    save.add_argument("destination", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        BUFFER.mkdir(parents=True, exist_ok=True)
        if args.command == "record":
            if args.retention < 1 or args.fps < 1 or not 0 <= args.quality <= 51:
                run.error("retention and fps must be positive and quality must be 0–51")
            record(args)
        else:
            snapshot(args.destination)
    except (OSError, subprocess.CalledProcessError) as error:
        raise SystemExit(str(error)) from error
    except KeyboardInterrupt:
        raise SystemExit(130) from None


if __name__ == "__main__":
    main()
