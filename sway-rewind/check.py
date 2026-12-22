"""Exercise the packaged CLI and the module's command on stock headless Sway."""

import json
import os
import shlex
import subprocess
import time
from contextlib import ExitStack
from pathlib import Path

runtime = Path(os.environ["XDG_RUNTIME_DIR"])
buffer = Path.home() / ".cache/sway-rewind"
config = runtime / "config"
config.write_text("xwayland disable\nswaybg_command -\noutput HEADLESS-2 mode 321x241\n")
snapshot = ["sway-rewind", "snapshot", "saved video"]
record = shlex.split(os.environ["command"])
assert record[1:] == ["record", "--retention", "3", "--fps", "2", "--quality", "18", "--output", "HEADLESS-2"]


def stop(process: subprocess.Popen[bytes]) -> None:
    process.terminate()
    process.wait(timeout=5)


with ExitStack() as stack:
    sway = subprocess.Popen(["sway", "-c", str(config)])
    stack.callback(stop, sway)
    while not (runtime / "wayland-1").is_socket():
        assert sway.poll() is None
        time.sleep(0.05)
    os.environ["WAYLAND_DISPLAY"] = "wayland-1"
    assert subprocess.run(snapshot).returncode != 0
    assert subprocess.run(["sway-rewind", "record", "--fps", "0"]).returncode != 0

    recorder = subprocess.Popen(record)
    stack.callback(stop, recorder)
    while not list(buffer.glob("*.mp4")):
        assert recorder.poll() is None
        time.sleep(0.05)
    assert subprocess.run(record).returncode != 0
    time.sleep(1.25)
    saved = Path(subprocess.check_output(snapshot, text=True).strip())
    videos = sorted(saved.iterdir())
    assert len(videos) >= 2 and all(path.suffix == ".mp4" for path in videos)
    assert saved.stat().st_mode & 0o077 == buffer.stat().st_mode & 0o077 == 0
    assert subprocess.run(snapshot).returncode != 0
    while any((buffer / path.name).exists() for path in videos):
        assert recorder.poll() is None
        time.sleep(0.1)
    assert list(buffer.glob("*.mp4"))
    for path in videos:
        video, = json.loads(subprocess.check_output([
            "ffprobe", "-v", "error", "-show_streams", "-of", "json", path,
        ]))["streams"]
        assert video["codec_name"] == "h264" and video["avg_frame_rate"] == "2/1"
        assert (video["width"], video["height"]) == (322, 242)
        assert 1 <= int(video["nb_frames"]) <= 6
        subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-i", path, "-f", "null", "-"], check=True)
