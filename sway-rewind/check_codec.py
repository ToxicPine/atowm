"""Check sparse Zstd updates against known RGB pixels in an odd-sized window."""

import argparse
import json
import os
import struct
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import av
from compression import zstd

sys.path.insert(0, sys.argv[1])
import rewind
from window import frames as read_frames

W, H = 451, 289
Rect = tuple[int, int, int, int]


def frame(n: int, movies: list[Rect]) -> tuple[bytes, bytearray]:
    # Scroll narrow coloured strokes over a solid background. Move and resize
    # textured windows on top and let the desktop occlude them in turn.
    rgb = bytearray()
    protected = bytearray()
    for y in range(H):
        for x in range(W):
            movie = any(l <= x < r and t <= y < b for l, t, r, b in movies)
            if 135 <= x < 204 and 97 <= y < 142:  # opaque popup
                movie = False
            # A playback bar and a dim separator inside the moving image.
            if movie and (y in (153, 154) or x in (273, 274)):
                protected.append(True)
                rgb.extend((255, 255, 255) if y in (153, 154) else (64, 105, 144))
                continue
            protected.append(not movie)
            if movie:
                v = (x * 3 + y * 5 + n * 7) % 53
                rgb.extend((32 + v, 80 + v, 120 + v))
            elif (x + n * 3) % 13 < 2 and y % 11 < 8:
                rgb.extend((253, 91, 153))
            else:
                rgb.extend((18, 23, 29))
    return bytes(rgb), protected


def check(clip: Path, quality: int, *, movie_first: bool = False) -> None:
    scenes = [
        frame(0, []),
        frame(1, []),
        frame(2, [(21, 11, 338, 225)]),
        frame(3, [(151, 25, 449, 281)]),
        frame(4, [(1, 9, 164, 201), (224, 61, 443, 282)]),
    ]
    scenes.extend([scenes[-1], scenes[-1], frame(5, [])])  # pause, then close
    # Several tiny shell updates should preserve every unaffected scanline.
    for row in (0, H - 1, H // 2):
        pixels = bytearray(scenes[-1][0])
        pixels[row * W * 3:row * W * 3 + 3] = b"abc"
        scenes.append((bytes(pixels), scenes[-1][1]))
    if movie_first:
        scenes = scenes[2:]
    args = argparse.Namespace(quality=quality, fps=1, system_audio=False)
    with clip.open("wb") as file:
        writer = rewind.Clip(file, datetime.now(UTC), args)
        for i, (rgb, _) in enumerate(scenes):
            window = {"id": 42, "app": "editor", "title": 'A → B\n{"quoted":true}'}
            writer.sample(i * 1000, {}, {"x": window}, {"x": (W, H, rgb)}, {})
        writer.finish(len(scenes) * 1000)

    # Independent packet and timestamp check with stock FFmpeg. One stream
    # must also be extractable as a complete checksummed Zstd frame.
    stream = subprocess.check_output([
        "ffmpeg", "-v", "error", "-xerror", "-i", clip, "-map", "0:v:0", "-c", "copy", "-f", "data", "-",
    ])
    width, height, predict, count, top, rows = struct.unpack_from(">IIBIII", zstd.decompress(stream))
    assert (width, height, count, top, rows) == (W, H, 1, 0, H)
    assert predict == movie_first
    media = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v", "-show_packets", "-show_streams", "-of", "json", clip,
    ]))
    video, = media["streams"]
    assert (video["width"], video["height"]) == (W, H)
    packets = media["packets"]
    assert [p["pts"] for p in packets if "K" in p["flags"]] == [0]
    assert all(a["pts"] + a["duration"] == b["pts"] for a, b in zip(packets, packets[1:]))
    assert packets[-1]["pts"] + packets[-1]["duration"] == len(scenes) * 1000
    frames = {start // 1000: rgb for start, _, _, _, rgb in read_frames(clip, 0)}
    assert (4 if movie_first else 6) not in frames, "A static window must not produce duplicate frames"
    for i, (original, protected) in enumerate(scenes):
        restored = frames[max(t for t in frames if t <= i)]
        if not quality or i + (2 if movie_first else 0) not in (2, 3, 4):
            assert original == restored, i
            continue
        changed = [j for j in range(W * H) if original[3*j:3*j+3] != restored[3*j:3*j+3]]
        assert len(changed) > 10_000, "Motion reduction was bypassed"
        assert not any(protected[j] for j in changed), f"Damaged UI in frame {i}"
    data = subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", clip, "-map", "0:s", "-c", "copy", "-f", "srt", "-",
    ], text=True)
    assert json.loads(data.splitlines()[2])["windows"] == [{**window, "stream": 0}]


def resize(clip: Path) -> None:
    # Start a new clip in the middle of a drag. The old image must stand
    # alone, and motion in the next sample must not degrade the first refresh.
    before = (2, 1, b"abcdef")
    movie = [(21, 11, 338, 225)]
    after, _ = frame(2, movie)
    moving, _ = frame(3, movie)
    window = {"id": 42, "app": "editor"}
    with clip.open("wb") as file:
        writer = rewind.Clip(file, datetime.now(UTC), argparse.Namespace(quality=23, system_audio=False))
        for pts in (0, 200):
            writer.sample(pts, {}, {"x": {**window, "held": True}}, {"x": before}, {})
        writer.sample(400, {}, {"x": window.copy()}, {"x": (W, H, after)}, {}, previously_held={"x"})
        writer.sample(600, {}, {"x": window.copy()}, {"x": (W, H, moving)}, {})
        writer.finish(800)
    assert list(read_frames(clip, 0)) == [(0, 400, *before)]
    first, second = read_frames(clip, 1)
    assert first == (400, 600, W, H, after)
    assert second[-1] != moving, "Motion reduction did not resume after the refresh"


def sparse(clip: Path) -> None:
    # Two tiny updates far apart over a detailed image should cost only the
    # affected rows. A blank or repetitive test image hides this regression.
    import random

    rgb = random.Random(42).randbytes(W * H * 3)
    changed = b"abc" + rgb[3:-3] + b"xyz"
    # Only updates count toward early rotation, even with a huge keyframe.
    with clip.open("wb") as file, patch.object(rewind, "UPDATE_LIMIT", 1):
        writer = rewind.Clip(file, datetime.now(UTC), argparse.Namespace(quality=0, system_audio=False))
        for i, pixels in enumerate((rgb, rgb, changed, changed)):
            writer.sample(i * 750, {}, {"x": {"id": 1, "app": "test"}}, {"x": (W, H, pixels)}, {})
            assert writer.full() == (i >= 2)
        writer.finish(3000)
    assert list(read_frames(clip, 0)) == [(0, 1500, W, H, rgb), (1500, 3000, W, H, changed)]
    with av.open(str(clip)) as file:
        first, delta = (p for p in file.demux(video=0) if p.size)
        assert delta.size < 3 * W * 3 < first.size


def retention(folder: Path) -> None:
    with patch.object(rewind, "BUFFER", folder):
        now = time.time()
        for i in range(4):
            path = folder / f"{i}.mkv"
            path.write_bytes(b"test")
            os.utime(path, (now - i, now - i))
        rewind.prune(60, 8)
        assert sorted(p.name for p in folder.glob("*.mkv")) == ["0.mkv", "1.mkv"]
        rewind.prune(60, 1)
        assert [p.name for p in folder.glob("*.mkv")] == ["0.mkv"]


with TemporaryDirectory() as folder:
    retention(Path(folder))
    sparse(Path(folder) / "sparse.mkv")
    resize(Path(folder) / "resize.mkv")
    for quality in (23, 0):
        check(Path(folder) / f"{quality}.mkv", quality)
    check(Path(folder) / "movie.mkv", 23, movie_first=True)
