import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch

from atowm.status import audio, camera
from atowm.status.capture import Sink


class Audio(unittest.TestCase):
    def test_output_switch_waits_for_wireplumber(self) -> None:
        replies = [
            "",
            "id 12, type PipeWire:Interface:Node",
            subprocess.CalledProcessError(1, "wpctl"),
            "id 19, type PipeWire:Interface:Node",
        ]
        with patch.object(audio, "run", side_effect=replies) as run, patch.object(audio.time, "sleep"):
            self.assertEqual(audio.select_sink(Sink(19, 93, "Speakers", "")), 19)
            self.assertEqual(
                run.call_args_list,
                [call("wpctl", "set-default", "19")] + [call("wpctl", "inspect", audio.SINK)] * 3,
            )

        with patch.object(audio, "run", return_value=replies[1]), patch.object(audio.time, "sleep"):
            with self.assertRaises(ValueError):
                audio.select_sink(Sink(19, 93, "Speakers", ""))

    def test_ignored_writes_do_not_pass_as_success(self) -> None:
        sink = Sink(12, 54, "Headphones", "Bluetooth")
        with patch.object(audio, "run", return_value="Volume: 0.80"):
            with self.assertRaises(ValueError):
                audio.volume(sink, 20)
            with self.assertRaises(ValueError):
                audio.volume(sink, muted=True)
        with patch.object(audio, "run", return_value="Volume: unknown"):
            with self.assertRaisesRegex(ValueError, "Microphone state unknown"):
                audio.microphone()


class Camera(unittest.TestCase):
    def test_service_result_wins_over_the_request(self) -> None:
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(camera, "run", return_value="ActiveState=active\nLoadState=loaded") as run,
        ):
            state = Path(folder) / "atowm"
            disabled = state / "camera-disabled"
            self.assertIs(camera.camera(state, False), True)
            self.assertEqual(run.call_args_list[0], call("systemctl", "--user", "stop", camera.SERVICE))
            self.assertTrue(disabled.exists())
            self.assertIs(camera.camera(state, True), True)
            self.assertEqual(
                run.call_args_list[-2], call("systemctl", "--user", "start", camera.SERVICE)
            )
            self.assertFalse(disabled.exists())

    def test_only_a_missing_unit_is_absent(self) -> None:
        state = Path("/unused")
        with patch.object(camera, "run") as run:
            run.return_value = "LoadState=not-found\nActiveState=inactive"
            self.assertIsNone(camera.camera(state))
            run.return_value = "LoadState=loaded\nActiveState=inactive"
            self.assertIs(camera.camera(state), False)
            for output in (
                "LoadState=loaded\nActiveState=failed",
                "LoadState=loaded\nActiveState=activating",
                "",
            ):
                run.return_value = output
                with self.subTest(output=output), self.assertRaises(ValueError):
                    camera.camera(state)
