"""Exercise the packaged CLI and the module's command on stock headless Sway."""

import cmath
import json
import os
import shlex
import subprocess
import time
from array import array
from contextlib import ExitStack
from pathlib import Path
from typing import Any

runtime = Path(os.environ["XDG_RUNTIME_DIR"])
buffer = Path(os.environ["TMPDIR"]) / f"sway-rewind-{os.getuid()}"
config = runtime / "config"
config.write_text("xwayland disable\nswaybg_command -\noutput HEADLESS-2 mode 321x241\n")
saved = Path("saved video")
record = shlex.split(os.environ["command"])
assert record[1:] == ["record", "--retention", "3", "--fps", "2", "--quality", "18", "--output", "HEADLESS-2"]


def stop(process: subprocess.Popen[bytes]) -> None:
    process.terminate()
    process.wait(timeout=5)


def snapshot(destination: Path, error: bytes = b"") -> None:
    result = subprocess.run(["sway-rewind", "snapshot", destination], capture_output=True)
    assert result.stdout == b""
    if error:
        assert result.returncode and result.stderr.startswith(error) and result.stderr.count(b"\n") == 1
    else:
        assert result.returncode == 0 and result.stderr == b"", result.stderr


def streams(path: Path) -> list[dict[str, Any]]:
    return json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_streams", "-of", "json", path,
    ]))["streams"]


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

    def save(name: str) -> list[Path]:
        snapshot(Path(name))
        return sorted(Path(name).glob("*.mp4"))

    def samples(path: Path) -> array[int]:
        video, audio = streams(path)
        assert video["codec_name"] == "h264" and audio["codec_name"] == "aac"
        assert audio["channels"] == 2 and audio["sample_rate"] == "48000"
        assert float(video["start_time"]) == float(audio["start_time"]) == 0
        assert abs(float(video["duration"]) - float(audio["duration"])) < 0.002
        data = subprocess.check_output([
            "ffmpeg", "-v", "error", "-xerror", "-i", path,
            "-map", "0:v", "-f", "null", "-", "-map", "0:a", "-ac", "1", "-ar", "8000", "-f", "s16le", "-",
        ])
        # AAC decoders can return padding beyond the track's presentation end.
        count = round(float(audio["duration"]) * 8000)
        assert 0 < count <= len(data) // 2
        return array("h", data)[:count]

    def check_tone(data: array[int], hz: int) -> None:
        # Check the playback and microphone frequencies separately in each
        # 100 ms window, including the windows on both sides of every cut.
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

            assert level(hz) > 600 and (hz == 1200 or level(1200) < 100), (i, hz, level(hz), level(1200))

    pipewire = service("pipewire")
    while not (runtime / "pipewire-0").is_socket():
        time.sleep(0.05)
    service("wireplumber")
    while "WirePlumber" not in subprocess.check_output(["wpctl", "status"], text=True, stderr=subprocess.DEVNULL, timeout=5):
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

    command = shlex.split(os.environ["audioCommand"])
    assert command == [*record, "--system-audio"]
    recorder = subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        env={**os.environ, "PIPEWIRE_NODE": str(mic["object.serial"])},
    )
    stack.callback(stop, recorder)
    time.sleep(0.8)
    assert not any(samples(save("no sink")[-1]))
    first = sink("first", 100, 440)
    time.sleep(0.5)
    save("warmup")
    time.sleep(4.1)
    clips = save("during")
    assert len(clips) >= 2
    time.sleep(1)
    after = save("after")[-1]
    assert after not in clips

    second = sink("second", 200, 880)
    time.sleep(0.5)
    save("switch")
    time.sleep(1)
    check_tone(samples(save("second")[-1]), 880)
    stop(first)
    stop(second)
    time.sleep(0.5)
    save("disconnect")
    time.sleep(1)
    assert not any(samples(save("silent")[-1]))
    assert recorder.poll() is None
    stop(recorder)
    assert recorder.communicate(timeout=5) == (b"", b"") and recorder.returncode == 0
    assert not any((buffer / path.name).exists() for path in clips)
    data = array("h")
    for clip in [*clips, after]:
        data.extend(samples(clip))
    check_tone(data, 440)

    # A lost PipeWire server must let the user service restart the recorder.
    restarted = service(*command)
    time.sleep(0.5)
    assert restarted.poll() is None
    stop(pipewire)
    assert restarted.wait(timeout=5) != 0


with ExitStack() as stack:
    sway = subprocess.Popen(["sway", "-c", str(config)])
    stack.callback(stop, sway)
    while not (runtime / "wayland-1").is_socket():
        assert sway.poll() is None
        time.sleep(0.05)
    os.environ["WAYLAND_DISPLAY"] = "wayland-1"
    buffer.symlink_to(runtime)
    snapshot(saved, b"Unsafe buffer")
    buffer.unlink()
    buffer.mkdir(mode=0o700)
    buffer.chmod(0o755)
    snapshot(saved, b"Unsafe buffer")
    buffer.rmdir()
    snapshot(saved, b"No recorded segments")
    assert subprocess.run(["sway-rewind", "record", "--fps", "0"]).returncode != 0

    recorder = subprocess.Popen(record, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    stack.callback(stop, recorder)
    while not list(buffer.glob("*.mp4")):
        assert recorder.poll() is None
        time.sleep(0.05)
    assert subprocess.run(record).returncode != 0
    time.sleep(1.25)
    snapshot(saved)
    videos = sorted(saved.iterdir())
    assert len(videos) >= 2 and all(path.suffix == ".mp4" for path in videos)
    assert saved.stat().st_mode & 0o077 == buffer.stat().st_mode & 0o077 == 0
    snapshot(saved, b"Destination already exists")
    while any((buffer / path.name).exists() for path in videos):
        assert recorder.poll() is None
        time.sleep(0.1)
    assert list(buffer.glob("*.mp4"))
    for path in videos:
        video, = streams(path)
        assert video["codec_name"] == "h264" and video["avg_frame_rate"] == "2/1"
        assert (video["width"], video["height"]) == (322, 242)
        assert 1 <= int(video["nb_frames"]) <= 6
        subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-i", path, "-f", "null", "-"], check=True)

    stop(recorder)
    assert recorder.communicate(timeout=5) == (b"", b"") and recorder.returncode == 0
    audio_check(stack)
