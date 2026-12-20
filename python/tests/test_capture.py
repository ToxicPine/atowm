import json
import tempfile
import unittest
from pathlib import Path

from atowm.status.capture import Source, changes, direct_recorder


class Capture(unittest.TestCase):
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
            list(changes(stream.splitlines(keepends=True))),
            [
                set(),
                {Source.SCREEN},
                {Source.SCREEN, Source.MIC},
                set(Source),
                {Source.CAMERA, Source.MIC},
                set(),
            ],
        )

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
