"""Exercise the packaged CLI and the module's command on stock headless Sway."""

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
from typing import Any

sys.path.insert(0, sys.argv[1])
import rewind
from atowm_common.events import event_path

runtime = Path(os.environ["XDG_RUNTIME_DIR"])
buffer = Path(os.environ["TMPDIR"]) / f"sway-rewind-{os.getuid()}"
config = runtime / "config"
config.write_text("xwayland disable\nswaybg_command -\noutput HEADLESS-2 mode 321x241\n")
saved = Path("saved video")
record = shlex.split(os.environ["command"])
assert record[1:] == [
    "record", "--retention", "3", "--max-size-mib", "128",
    "--fps", "2", "--quality", "18", "--output", "HEADLESS-2",
]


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


def burst_check(stack: ExitStack) -> None:
    """The first damage after an idle request can be older than this sample."""
    script = r"""
        printf '\033[?25l'
        for color in '192;16;16' '24;192;40'; do
            while [ ! -e "${color}" ]; do sleep .01; done
            printf '\033[48;2;%sm\033[2J' "${color}"
        done
        sleep 15
    """
    process = subprocess.Popen(["foot", "-T", "burst", "sh", "-c", script], stderr=subprocess.DEVNULL)
    stack.callback(stop, process)
    while True:
        assert process.poll() is None
        _, windows = rewind.desktop(None)
        ids = {k: w for k, w in windows.items() if w["title"] == "burst"}
        if ids and any(rewind.grab(ids)[0].values()):
            break
        time.sleep(0.05)
    time.sleep(0.15)
    # Leave an idle capture pending. The first paint satisfies that request.
    while rewind.grab(ids)[0]:
        time.sleep(0.05)
    for color in ("192;16;16", "24;192;40"):
        Path(color).touch()
        time.sleep(0.20)
    ((width, height, pixels),) = rewind.grab(ids)[0].values()
    assert pixels.count(bytes((24, 192, 40))) > width * height // 2, "Captured stale first paint"
    stop(process)
    rewind.grab({})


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
        return sorted(Path(name).glob("*.mkv"))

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
        env={**os.environ, "PIPEWIRE_NODE": str(mic["object.serial"])}, start_new_session=True,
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
    time.sleep(0.5)
    assert restarted.poll() is None
    stop(pipewire)
    assert restarted.wait(timeout=5) != 0
    assert set(buffer.glob("*.mkv")) - before


with ExitStack() as stack:
    sway = subprocess.Popen(["sway", "-c", str(config)])
    stack.callback(stop, sway)
    while not (runtime / "wayland-1").is_socket():
        assert sway.poll() is None
        time.sleep(0.05)
    os.environ["WAYLAND_DISPLAY"] = "wayland-1"
    os.environ["SWAYSOCK"] = str(next(runtime.glob("sway-ipc.*.sock")))

    rewind.sway.use(os.environ["SWAYSOCK"])

    def swaycmd(command: str) -> None:
        subprocess.run(["swaymsg", command], check=True, stdout=subprocess.DEVNULL)

    def events(path: Path) -> list[dict]:
        text = subprocess.check_output([
            "ffmpeg", "-v", "error", "-i", path, "-map", "0:s", "-c", "copy", "-f", "srt", "-",
        ], text=True)
        return [json.loads(row) for row in text.splitlines() if row.startswith("{")]

    def terminal(title: str) -> subprocess.Popen[bytes]:
        process = subprocess.Popen([
            "foot", "-o", "font=DejaVu Sans Mono:size=10", "-T", title, "sh", "-c", "printf '\\033[31mhello\\033[0m\\n'; sleep 60",
        ], stderr=subprocess.DEVNULL)
        stack.callback(stop, process)
        while title not in subprocess.check_output(["swaymsg", "-r", "-t", "get_tree"], text=True):
            assert process.poll() is None
            time.sleep(0.05)
        return process

    buffer.symlink_to(runtime)
    snapshot(saved, b"Unsafe buffer")
    buffer.unlink()
    buffer.mkdir(mode=0o700)
    buffer.chmod(0o755)
    snapshot(saved, b"Unsafe buffer")
    buffer.rmdir()
    snapshot(saved, b"No recorded segments")
    assert subprocess.run(["sway-rewind", "record", "--fps", "0"]).returncode != 0

    listener = stack.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET))
    listener.bind(str(event_path(runtime, os.environ["WAYLAND_DISPLAY"])))
    listener.listen()
    listener.settimeout(5)
    recorder = subprocess.Popen(record, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    stack.callback(stop, recorder)
    client = stack.enter_context(listener.accept()[0])
    # Both outputs can occupy the same coordinates, or trade places between
    # samples. Only the name identifies the intended output. Unknown stays private.
    notice = {"title": "brief", "output": "HEADLESS-2"}
    private = [{"title": "other output", "output": "HEADLESS-1"}, {"title": "unknown", "output": None}]
    initial = {"notifications": private, "quiet": False}
    client.send(json.dumps({"time": time.monotonic(), "event": "shell", "state": initial}).encode())
    client.send(json.dumps({"time": time.monotonic(), "event": "quiet", "value": True}).encode())
    swaycmd("output HEADLESS-1 position 321 0; output HEADLESS-2 position 0 0")
    for value in [[notice, *private], []]:
        client.send(json.dumps({
            "time": time.monotonic(), "event": "notifications", "value": value,
        }).encode())
        time.sleep(0.05)
    while not list(buffer.glob("*.mkv")):
        assert recorder.poll() is None
        time.sleep(0.05)
    assert subprocess.run(record).returncode != 0
    swaycmd("focus output HEADLESS-2")
    terminal("rewind-test")
    time.sleep(1.25)
    snapshot(saved)
    videos = sorted(saved.iterdir())
    assert len(videos) >= 2 and all(path.suffix == ".mkv" for path in videos)
    assert saved.stat().st_mode & 0o077 == buffer.stat().st_mode & 0o077 == 0
    snapshot(saved, b"Destination already exists")
    while any((buffer / path.name).exists() for path in videos):
        assert recorder.poll() is None
        time.sleep(0.1)
    assert list(buffer.glob("*.mkv"))
    assert streams(videos[0])[0]["codec_name"] == "subrip"  # empty desktop
    first = events(videos[0])
    assert next(e["state"] for e in first if e["event"] == "shell") == {"quiet": False, "notifications": []}
    assert next(e["value"] for e in first if e["event"] == "quiet") is True
    assert events(videos[1])[0]["shell"] == {"quiet": True, "notifications": []}
    assert [e["value"] for e in first if e["event"] == "notifications"] == [[notice], []]
    assert all(e["event"] == "checkpoint" for e in [events(p)[0] for p in videos])
    video, subs = streams(videos[-1])
    assert video["codec_type"] == "video" and subs["codec_name"] == "subrip"
    assert not subs["disposition"]["default"]
    # An independent grab checks the channel order and orientation of SHM.
    layout = [e for e in events(videos[-1]) if "windows" in e][-1]
    window, = layout["windows"]
    assert window["title"] == "rewind-test" and window["stream"] == video["index"]
    rect = window["rect"]
    region = f"{rect['x']},{rect['y']} {rect['width']}x{rect['height']}"
    ppm = subprocess.check_output(["grim", "-g", region, "-t", "ppm", "-"], timeout=5)
    rgb = subprocess.check_output([
        "sway-rewind", "window", videos[-1], str(video["index"]), str(round(float(video["start_time"]) * 1000)),
    ])
    assert ppm == rgb
    failed = subprocess.run(["sway-rewind", "window", videos[-1], str(subs["index"]), "0"], capture_output=True)
    assert failed.returncode == 1 and not failed.stdout and b"No window stream" in failed.stderr
    # A malformed optional page must not abort the whole recording during output filtering.
    client.send(json.dumps({"time": time.monotonic(), "event": "notifications", "value": [None]}).encode())
    listener.close()
    client.close()

    # A second toplevel joins mid-clip, changes size, moves and closes.
    # Motion alone should only cost a subtitle cue.
    swaycmd("output HEADLESS-2 mode 820x600")
    time.sleep(0.7)
    stop(recorder)
    assert recorder.communicate(timeout=5) == (b"", b"") and recorder.returncode == 0
    last = [e for e in events(max(buffer.glob("*.mkv"))) if "outputs" in e][-1]
    assert last["outputs"]["HEADLESS-2"]["rect"]["width"] == 820
    # Allow the entire move and resize sequence to fit in one clip even
    # on builders where starting the second terminal takes a while.
    service_env = os.environ.copy()
    service_env.pop("SWAYSOCK")
    extra = runtime / "sway-ipc.other.sock"
    with socket.socket(socket.AF_UNIX) as other:
        other.bind(str(extra))
        result = subprocess.run(record, env=service_env, capture_output=True, timeout=5)
        assert result.returncode == 1 and not result.stdout and b"2 Sway sockets" in result.stderr
    extra.unlink()
    recorder = subprocess.Popen(
        ["sway-rewind", "record", "--fps", "5", "--output", "HEADLESS-2"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=service_env,
    )
    stack.callback(stop, recorder)
    time.sleep(0.7)
    second = terminal("rewind-second")
    swaycmd("floating enable; resize set width 300 px height 240 px")
    time.sleep(1.0)
    # A sample can catch the new terminal while it is still tiled. Start
    # assertions at the settled floating size immediately before the move.
    _, windows = rewind.desktop("HEADLESS-2")
    before = next(w["rect"] for w in windows.values() if w["title"] == "rewind-second")
    swaycmd("move position 33 54")
    time.sleep(0.65)
    # Keep changing size across multiple samples. Only the layout should
    # change until a new native image is available at the settled size.
    for width in range(320, 401, 10):
        swaycmd(f"resize set width {width} px height 300 px")
        time.sleep(0.10)
    time.sleep(1.0)
    stop(second)
    time.sleep(0.6)
    stop(recorder)
    assert recorder.communicate(timeout=5) == (b"", b"") and recorder.returncode == 0
    latest = max(buffer.glob("*.mkv"))
    layouts = [e for e in events(latest) if "windows" in e]
    positions = [w for e in layouts for w in e["windows"] if w["title"] == "rewind-second"]
    start = max(i for i, w in enumerate(positions) if w["rect"] == before)
    positions = positions[start:]
    moved = next(w for w in positions if w["rect"]["x"] != before["x"])
    held = [w for w in positions if w.get("held")]
    assert len({w["rect"]["width"] for w in held}) >= 2
    assert all(w["stream"] == moved["stream"] for w in held)
    assert positions[0]["stream"] == moved["stream"] != positions[-1]["stream"]
    assert not positions[-1].get("held")
    assert None not in {w["stream"] for w in positions}
    assert len({w["stream"] for w in positions}) == 2
    tracks = streams(latest)
    final = tracks[positions[-1]["stream"]]
    assert (final["width"], final["height"]) == tuple(positions[-1]["rect"][k] for k in ("width", "height"))
    assert len(layouts[-1]["windows"]) == 1
    for video in tracks:
        if video["codec_type"] == "video":
            at = str(round(float(video["start_time"]) * 1000))
            ppm = subprocess.check_output(["sway-rewind", "window", latest, str(video["index"]), at])
            assert ppm.startswith(f"P6\n{video['width']} {video['height']}\n".encode())
    snapshot(Path("stopped"))
    assert (Path("stopped") / latest.name).read_bytes() == latest.read_bytes()
    burst_check(stack)
    audio_check(stack)

    # Losing an output must publish the last successful samples before exit.
    before = set(buffer.glob("*.mkv"))
    recorder = subprocess.Popen(record, stderr=subprocess.DEVNULL)
    stack.callback(stop, recorder)
    time.sleep(0.8)
    subprocess.run([
        "swaymsg", "-s", str(next(runtime.glob("sway-ipc.*.sock"))),
        "output", "HEADLESS-2", "disable",
    ], check=True, stdout=subprocess.DEVNULL)
    assert recorder.wait(timeout=5) != 0
    recovered, = set(buffer.glob("*.mkv")) - before
    assert events(recovered)[0]["event"] == "checkpoint"
