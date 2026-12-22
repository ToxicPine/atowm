import json
import tempfile
import unittest
from pathlib import Path

from atowm.reading import Checking, Failed, Ready
from atowm.status.capture import Sink, Source, capture_activity, changes, direct_recorder


class Capture(unittest.TestCase):
    def test_capture_activity_preserves_known_activity_and_partial_failures(self) -> None:
        screen, mic = Source.SCREEN, Source.MIC
        failed = Failed("PipeWire unavailable")
        idle = Ready(frozenset[Source]())
        for stream, recorder, extra, expected in (
            (idle, Ready(False), set(), Ready(False)),
            (idle, Checking(), set(), Checking()),
            (failed, Checking(), set(), failed),
            (failed, Ready(True), set(), Ready(True)),
            (failed, Ready(False), {screen}, Ready(True)),
            (Ready(frozenset([screen])), failed, set(), Ready(True)),
        ):
            self.assertEqual(capture_activity(stream, recorder, extra)[screen], expected)
        self.assertEqual(capture_activity(idle, failed, set())[mic], Ready(False))
        self.assertEqual(capture_activity(failed, Ready(True), set())[mic], failed)

    def test_live_sources_and_removals(self) -> None:
        def node(ident: int, kind: str, name: str, state: str = "running") -> dict[str, object]:
            return {
                "id": ident,
                "type": "PipeWire:Interface:Node",
                "info": {"state": state, "props": {"media.class": kind, "media.name": name}},
            }

        batches = [
            [node(1, "Audio/Sink", "Playback"), node(2, "Video/Source", "Webcam", "idle")],
            [node(3, "Video/Source", "xdpw-stream-abc123")],
            [node(4, "Audio/Source", "Headset"), node(5, "Audio/Source", "Mic")],
            [{"id": 4, "info": None}],
            [node(2, "Video/Source", "Webcam")],
            [node(3, "Video/Source", "xdpw-stream-abc123", "suspended")],
            [{"id": 5, "info": None}, {"id": 2, "info": None}],
        ]
        stream = "\n".join(json.dumps(batch, indent=2) for batch in batches)
        self.assertEqual(
            [state.sources for state in changes(stream.splitlines(keepends=True), 0)],
            [
                set(),
                {Source.SCREEN},
                {Source.SCREEN, Source.MIC},
                {Source.SCREEN, Source.MIC},  # One of two inputs disappeared.
                set(Source),
                {Source.CAMERA, Source.MIC},
                set(),
            ],
        )

    def test_sink_lifetime_and_service_restart(self) -> None:
        props = {
            "media.class": "Audio/Sink",
            "node.description": "Headphones",
            "device.api": "bluez5",
            "object.serial": 94,
        }
        node = {"id": 7, "type": "PipeWire:Interface:Node", "info": {"state": "idle", "props": props}}
        error = {**node, "info": {"state": "error", "props": props}}
        batches = [[node], [node], [error], [node], [{"id": 7, "info": None}]]
        lines = "\n".join(json.dumps(batch, indent=2) for batch in batches).splitlines(keepends=True)
        sink = Sink(7, 94, "Headphones", "Bluetooth", 1)
        self.assertEqual([s.sinks for s in changes(lines, 1)], [(sink,), (), (sink,), ()])
        self.assertNotEqual(next(changes(lines, 2)).sinks, (sink,))

    def test_only_relevant_parameter_and_routing_changes_are_published(self) -> None:
        def node(volume: float, latency: int) -> dict[str, object]:
            return {
                "id": 2,
                "type": "PipeWire:Interface:Node",
                "info": {
                    "props": {"media.class": "Audio/Sink", "object.serial": 55},
                    "params": {"Props": [{"channelVolumes": [volume], "latency": latency}]},
                },
            }

        default = {
            "id": 8,
            "type": "PipeWire:Interface:Metadata",
            "props": {"metadata.name": "default"},
            "metadata": [{"key": "default.audio.sink", "value": {"name": "USB"}}],
        }
        settings = {**default, "id": 9, "props": {"metadata.name": "settings"}}
        batches = [[node(0.1, 0)], [node(0.1, 1)], [node(0.2, 1)], [default], [settings]]
        lines = "\n".join(json.dumps(b, indent=2) for b in batches).splitlines(keepends=True)
        first, louder, routed = changes(lines, 0)
        self.assertEqual(first.sinks, louder.sinks)
        self.assertNotEqual(first.levels, louder.levels)
        self.assertNotEqual(routed.routing_revision, louder.routing_revision)

    def test_empty_and_mixed_deltas_and_default_object_removal_invalidate_routes(self) -> None:
        metadata = {"id": 8, "type": "PipeWire:Interface:Metadata"}
        speaker = {"key": "default.audio.sink", "value": {"name": "USB"}}
        mic = {"key": "default.audio.source", "value": {"name": "Headset"}}
        batches = [
            [{**metadata, "props": {"metadata.name": "default"}, "metadata": [speaker]}],
            [{**metadata, "metadata": [{"key": "default.video.source"}]}],
            [{**metadata, "metadata": [speaker]}],
            [{**metadata, "metadata": [mic]}],
            [{**metadata, "metadata": []}],
            [{**metadata, "metadata": [mic]}],
            [{"id": 8, "info": None}],
        ]
        lines = "\n".join(json.dumps(b, indent=2) for b in batches).splitlines(keepends=True)
        revisions = [state.routing_revision for state in changes(lines, 0)]
        self.assertEqual(len(set(revisions)), len(batches))

    def test_missing_process_table_cannot_confirm_inactivity(self) -> None:
        with tempfile.TemporaryDirectory() as d, self.assertRaises(FileNotFoundError):
            direct_recorder(Path(d) / "missing")

    def test_direct_recording(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            proc = Path(d)
            entry = proc / "125"
            entry.mkdir()
            self.assertFalse(direct_recorder(proc))
            (entry / "comm").write_text("wf-recorder\n")
            self.assertTrue(direct_recorder(proc))
            (entry / "comm").write_text("wayvnc\n")
            self.assertFalse(direct_recorder(proc))
