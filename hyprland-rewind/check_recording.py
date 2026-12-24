"""Record synthetic windows with the packaged recorder, real desktop events and a private PipeWire.

The build sandbox has no graphics device for Hyprland, so `record` runs here with the window list
and images replaced. Everything after them is the packaged code.
"""

import cmath
import json
import os
import shlex
import signal
import socket
import subprocess
import sys
import time
from array import array
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from typing import Any

sys.path.insert(0, sys.argv[1])
W, H = 321, 241
runtime = Path(os.environ["XDG_RUNTIME_DIR"])
scene = runtime / "scene.json"


def paint(shade: int) -> bytes:
    return b"".join(bytes((shade, x % 256, y)) for y in range(H) for x in range(W))


def fake_recorder() -> None:
    """Run the recorder on the windows listed in the scene file, each with one flat shade."""
    def desktop(output: str | None) -> tuple[dict, dict]:
        windows = json.loads(scene.read_text())
        if windows is None:
            return {}, {}
        assert output == "DP-1"
        return {"DP-1": {"workspace": "1", "rect": {"x": 0, "y": 0, "width": 820, "height": 600}}}, {
            key: {"id": int(key), "app": "foot", "title": f"window {key}", "output": "DP-1",
                  "focused": True, "floating": False, "rect": {"x": x, "y": 0, "width": W, "height": H}}
            for key, (x, _) in windows.items()
        }

    shown: dict[str, int] = {}

    def grab(sizes: dict[str, tuple[int, int]]) -> tuple[dict, set]:
        windows = json.loads(scene.read_text()) or {}
        changed = {key: (W, H, paint(shade)) for key, (_, shade) in windows.items()
                   if key in sizes and shown.get(key) != shade}
        shown.update({key: shade for key, (_, shade) in windows.items()})
        return changed, set()

    sys.modules["capture"] = SimpleNamespace(grab=grab)  # type: ignore[assignment]
    sys.modules["hyprland"] = SimpleNamespace(desktop=desktop, connect=lambda _: None)  # type: ignore[assignment]
    import rewind

    sys.argv[:] = ["hyprland-rewind", *sys.argv[2:]]
    rewind.main()


if len(sys.argv) > 2:
    fake_recorder()
    raise SystemExit

from atowm_common.events import event_path  # noqa: E402

buffer = Path(os.environ["TMPDIR"]) / f"hyprland-rewind-{os.getuid()}"
arguments = shlex.split(os.environ["command"])[1:]
assert arguments == [
    "record", "--retention", "3", "--max-size-mib", "128",
    "--fps", "2", "--quality", "18", "--output", "DP-1",
]
assert shlex.split(os.environ["audioCommand"])[1:] == [*arguments, "--system-audio"]
record = [sys.executable, "-I", __file__, sys.argv[1], *arguments]


def show(**windows: tuple[int, int]) -> None:
    """Replace the visible windows. Each has a horizontal position and a shade."""
    draft = scene.with_suffix(".new")
    draft.write_text(json.dumps({key.removeprefix("w"): value for key, value in windows.items()}))
    draft.rename(scene)


def stop(process: subprocess.Popen[bytes]) -> None:
    process.terminate()
    process.wait(timeout=5)


def snapshot(destination: Path, error: bytes = b"") -> list[Path]:
    result = subprocess.run(["hyprland-rewind", "snapshot", destination], capture_output=True)
    assert result.stdout == b""
    if error:
        assert result.returncode and result.stderr.startswith(error) and result.stderr.count(b"\n") == 1
        return []
    assert result.returncode == 0 and result.stderr == b"", result.stderr
    return sorted(destination.glob("*.mkv"))


def streams(path: Path) -> list[dict[str, Any]]:
    return json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_streams", "-of", "json", path,
    ]))["streams"]


def events(path: Path) -> list[dict[str, Any]]:
    text = subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", path, "-map", "0:s", "-c", "copy", "-f", "srt", "-",
    ], text=True)
    return [json.loads(row) for row in text.splitlines() if row.startswith("{")]


def image(path: Path, video: dict[str, Any]) -> bytes:
    at = str(round(float(video["start_time"]) * 1000))
    return subprocess.check_output(["hyprland-rewind", "window", path, str(video["index"]), at])


def storage_check() -> None:
    saved = Path("refused")
    buffer.symlink_to(runtime)
    snapshot(saved, b"Unsafe buffer")
    buffer.unlink()
    buffer.mkdir(mode=0o700)
    buffer.chmod(0o755)
    snapshot(saved, b"Unsafe buffer")
    buffer.rmdir()
    snapshot(saved, b"No recorded segments")
    assert subprocess.run(["hyprland-rewind", "record", "--fps", "0"], stderr=subprocess.DEVNULL).returncode != 0


def event_check(stack: ExitStack) -> None:
    show()
    listener = stack.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET))
    listener.bind(str(event_path(runtime, os.environ["WAYLAND_DISPLAY"])))
    listener.listen()
    listener.settimeout(5)
    recorder = subprocess.Popen(record, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    stack.callback(stop, recorder)
    client = stack.enter_context(listener.accept()[0])

    def send(event: str, **data: object) -> None:
        client.send(json.dumps({"time": time.monotonic(), "event": event, **data}).encode())

    initial = {"quiet": False}
    send("shell", state=initial)
    send("quiet", value=True)
    # Even with --output and quiet mode, each delivery is an independent
    # event. Replacements share the ID and never become checkpoint state.
    notice = {"id": 1, "source": "Build", "title": "Job", "body": "started", "urgent": False}
    deliveries = [notice, {**notice, "body": "Done\n" + "details " * 80}]
    for value in deliveries:
        send("notification", value=value)
    while not list(buffer.glob("*.mkv")):
        assert recorder.poll() is None
        time.sleep(0.05)
    assert subprocess.run(record, stderr=subprocess.DEVNULL).returncode != 0
    show(w7=(12, 90))
    time.sleep(1.25)
    saved = Path("saved video")
    videos = snapshot(saved)
    assert len(videos) >= 2 and len(videos) == len(list(saved.iterdir()))
    assert saved.stat().st_mode & 0o077 == buffer.stat().st_mode & 0o077 == 0
    snapshot(saved, b"Destination already exists")
    while any((buffer / path.name).exists() for path in videos):
        assert recorder.poll() is None
        time.sleep(0.1)
    assert streams(videos[0])[0]["codec_name"] == "subrip"  # An empty desktop.
    first = events(videos[0])
    assert next(e["state"] for e in first if e["event"] == "shell") == initial
    assert next(e["value"] for e in first if e["event"] == "quiet") is True
    assert events(videos[1])[0]["shell"] == {"quiet": True}
    assert [e["value"] for p in videos for e in events(p) if e["event"] == "notification"] == deliveries
    assert all(events(path)[0]["event"] == "checkpoint" for path in videos)
    video, subs = streams(videos[-1])
    assert video["codec_type"] == "video" and subs["codec_name"] == "subrip"
    assert not subs["disposition"]["default"]
    window, = [e for e in events(videos[-1]) if "windows" in e][-1]["windows"]
    assert window["title"] == "window 7" and window["stream"] == video["index"]
    assert image(videos[-1], video) == f"P6\n{W} {H}\n255\n".encode() + paint(90)
    failed = subprocess.run(
        ["hyprland-rewind", "window", videos[-1], str(subs["index"]), "0"], capture_output=True,
    )
    assert failed.returncode == 1 and not failed.stdout and b"No window stream" in failed.stderr

    # A malformed notification disconnects the reader without ending the recording. Moving a window
    # only costs a subtitle cue. A second one joins and leaves with its own stream.
    send("notification", value=None)
    listener.close()
    client.close()
    snapshot(Path("cut"))
    show(w7=(40, 90), w8=(400, 30))
    time.sleep(0.8)
    show(w7=(40, 90))
    time.sleep(0.8)
    stop(recorder)
    assert recorder.communicate(timeout=5) == (b"", b"") and recorder.returncode == 0
    latest = max(buffer.glob("*.mkv"))
    layouts = [e["windows"] for e in events(latest) if "windows" in e]
    assert len(layouts[-1]) == 1 and layouts[-1][0]["rect"]["x"] == 40
    assert len({w["stream"] for windows in layouts for w in windows if w["id"] == 7}) == 1
    second = next(w["stream"] for windows in layouts for w in windows if w["id"] == 8)
    assert image(latest, streams(latest)[second]).endswith(paint(30))
    saved, = [path for path in snapshot(Path("stopped")) if path.name == latest.name]
    assert saved.read_bytes() == latest.read_bytes()


def audio_check(stack: ExitStack) -> None:
    def service(*command: str) -> subprocess.Popen[bytes]:
        process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        stack.callback(stop, process)
        return process

    def tone(hz: int, *options: str) -> None:
        filename = f"{hz}.wav"
        subprocess.run([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"sine=f={hz}:r=48000:d=45",
            "-ac", "2", filename,
        ], check=True)
        service("pw-play", *options, filename)

    def sink(name: str, priority: int, hz: int) -> subprocess.Popen[bytes]:
        output = service(
            "pw-cli", "-m", "create-node", "adapter",
            f"{{ factory.name=support.null-audio-sink node.name={name} media.class=Audio/Sink "
            f"priority.session={priority} audio.position=[ FL FR ] }}",
        )
        while f"{name}:monitor_FL" not in subprocess.check_output(["pw-link", "-l"], text=True):
            assert output.poll() is None and recorder.poll() is None
            time.sleep(0.05)
        tone(hz, "--target", name, "--properties", "{ node.dont-move=true node.dont-reconnect=true }")
        return output

    def samples(path: Path) -> array[int]:
        audio, video, subs = streams(path)
        assert video["codec_type"] == "video" and audio["codec_name"] == "opus"
        assert subs["codec_name"] == "subrip"
        assert audio["channels"] == 2 and audio["sample_rate"] == "48000"
        assert abs(float(video["start_time"]) - float(audio["start_time"])) < 0.01
        data = subprocess.check_output([
            "ffmpeg", "-v", "error", "-xerror", "-i", path,
            "-map", "0:a", "-ac", "1", "-ar", "8000", "-f", "s16le", "-",
        ])
        duration = float(subprocess.check_output([
            "ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path,
        ]))
        assert abs(len(data) / 16000 - duration) < 0.025
        return array("h", data)

    def check_tone(data: array[int], hz: int) -> None:
        # Check the playback and microphone frequencies separately in each
        # 100 ms window. A busy builder can starve the null sink, so silence
        # in some of them is fine, but the microphone never is.
        heard = []
        for i in range(0, len(data) - 799, 800):
            chunk = data[i:i + 800]

            def level(frequency: int) -> float:
                step = 2j * cmath.pi * frequency / 8000
                # Average magnitudes so a scheduling hiccup cannot cancel two
                # stretches of the same tone with different phase.
                return sum(
                    abs(sum(value * cmath.exp(step * n) for n, value in enumerate(chunk[j:j + 200])))
                    for j in range(0, len(chunk), 200)
                ) / len(chunk)

            assert hz == 1200 or level(1200) < level(hz) / 4 + 50, (i, hz, level(hz), level(1200))
            heard.append(level(hz) > 400)
        assert sum(heard) > len(heard) / 2, (hz, heard)

    pipewire = service("pipewire")
    while not (runtime / "pipewire-0").is_socket():
        time.sleep(0.05)
    service("wireplumber")
    while "WirePlumber" not in subprocess.check_output(
        ["wpctl", "status"], text=True, stderr=subprocess.DEVNULL, timeout=5,
    ):
        time.sleep(0.05)
    tone(1200, "--properties", "{ media.class=Audio/Source node.name=test-mic node.always-process=true }")
    while "test-mic:capture_FL" not in subprocess.check_output(["pw-link", "-o"], text=True, timeout=5):
        time.sleep(0.05)
    graph = json.loads(subprocess.check_output(["pw-dump"], timeout=5))
    nodes = [item["info"]["props"] for item in graph if item["type"] == "PipeWire:Interface:Node"]
    mic = next(node for node in nodes if node["node.name"] == "test-mic")

    # Prove the synthetic input really is producing audio before testing isolation.
    # pw-record 1.6 can exit 1 on reaching --sample-count even on success.
    probe = subprocess.run([
        "pw-record", "--raw", "--target", "test-mic", "--sample-count", "24000", "-",
    ], stdout=subprocess.PIPE, timeout=5).stdout
    assert len(probe) == 24000 * 4
    # Downsample one channel from 48 kHz stereo to 8 kHz.
    check_tone(array("h", probe)[::12][-1600:], 1200)

    command = [*record, "--system-audio"]
    recorder = subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        env={**os.environ, "PIPEWIRE_NODE": str(mic["object.serial"])}, start_new_session=True,
    )
    stack.callback(stop, recorder)
    time.sleep(1.2)
    assert not any(samples(snapshot(Path("no sink"))[-1]))
    first = sink("first", 100, 440)
    time.sleep(0.5)
    snapshot(Path("warmup"))
    time.sleep(4.1)
    clips = snapshot(Path("during"))
    assert len(clips) >= 2
    time.sleep(1)
    after = snapshot(Path("after"))[-1]
    assert after not in clips

    second = sink("second", 200, 880)
    time.sleep(0.5)
    snapshot(Path("switch"))
    time.sleep(1)
    check_tone(samples(snapshot(Path("second"))[-1]), 880)
    stop(first)
    stop(second)
    time.sleep(0.5)
    snapshot(Path("disconnect"))
    time.sleep(1)
    assert not any(samples(snapshot(Path("silent"))[-1]))
    assert recorder.poll() is None
    before = set(buffer.glob("*.mkv"))
    os.killpg(recorder.pid, signal.SIGINT)
    assert recorder.communicate(timeout=5) == (b"", b"") and recorder.returncode == 0
    assert set(buffer.glob("*.mkv")) - before
    assert not any((buffer / path.name).exists() for path in clips)
    data = array("h")
    for clip in [*clips, after]:
        data.extend(samples(clip))
    check_tone(data, 440)

    # A lost PipeWire server must let the user service restart the recorder.
    before = set(buffer.glob("*.mkv"))
    restarted = service(*command)
    time.sleep(1)
    assert restarted.poll() is None
    stop(pipewire)
    assert restarted.wait(timeout=5) != 0
    assert set(buffer.glob("*.mkv")) - before


with ExitStack() as stack:
    os.environ["WAYLAND_DISPLAY"] = "wayland-1"
    storage_check()
    event_check(stack)
    audio_check(stack)

    # Losing an output must publish the last successful samples before exit.
    before = set(buffer.glob("*.mkv"))
    recorder = subprocess.Popen(record, stderr=subprocess.DEVNULL)
    stack.callback(stop, recorder)
    time.sleep(1)
    scene.write_text("null")
    assert recorder.wait(timeout=5) != 0
    recovered, = set(buffer.glob("*.mkv")) - before
    assert events(recovered)[0]["event"] == "checkpoint"
