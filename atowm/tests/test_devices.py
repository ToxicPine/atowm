import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch

from atowm.status.capture import Source
from atowm.status.devices import CAMERA, MIC, device_state


class Devices(unittest.TestCase):
    def test_microphone_reads_back_each_change(self) -> None:
        with patch(
            "atowm.status.devices.run", side_effect=["", "Volume: 0.80 [MUTED]", "", "Volume: 0.80"]
        ) as run:
            self.assertIs(device_state(Source.MIC, False), False)
            self.assertIs(device_state(Source.MIC, True), True)
            self.assertEqual(
                run.call_args_list,
                [
                    call("wpctl", "set-mute", MIC, "1"),
                    call("wpctl", "get-volume", MIC),
                    call("wpctl", "set-mute", MIC, "0"),
                    call("wpctl", "get-volume", MIC),
                ],
            )

    def test_camera_follows_service_even_if_result_differs_from_request(self) -> None:
        with (
            tempfile.TemporaryDirectory() as state,
            patch.dict("os.environ", XDG_STATE_HOME=state),
            patch("atowm.status.devices.run", return_value="ActiveState=active\nLoadState=loaded") as run,
        ):
            disabled = Path(state) / "atowm/camera-disabled"
            self.assertIs(device_state(Source.CAMERA, False), True)
            self.assertEqual(run.call_args_list[0], call("systemctl", "--user", "stop", CAMERA))
            self.assertTrue(disabled.exists())
            run.return_value = "LoadState=loaded\nActiveState=failed"
            with self.assertRaisesRegex(ValueError, "Camera service failed"):
                device_state(Source.CAMERA)
            run.return_value = "LoadState=loaded\nActiveState=active"
            self.assertIs(device_state(Source.CAMERA, True), True)
            self.assertEqual(run.call_args_list[-2], call("systemctl", "--user", "start", CAMERA))
            self.assertFalse(disabled.exists())
        with patch("atowm.status.devices.run", return_value="LoadState=loaded\nActiveState=inactive"):
            self.assertIs(device_state(Source.CAMERA), False)

    def test_missing_or_transitioning_services_are_unavailable(self) -> None:
        for output in (
            "LoadState=not-found\nActiveState=inactive",
            "LoadState=loaded\nActiveState=activating",
            "",
        ):
            with patch("atowm.status.devices.run", return_value=output):
                if "not-found" in output:
                    self.assertIsNone(device_state(Source.CAMERA))
                else:
                    with self.assertRaises(ValueError):
                        device_state(Source.CAMERA)
                with self.assertRaises(ValueError):
                    device_state(Source.MIC)
        for error in (
            FileNotFoundError(),
            subprocess.TimeoutExpired("wpctl", 3),
            subprocess.CalledProcessError(1, "wpctl"),
        ):
            with patch("atowm.status.devices.run", side_effect=error):
                with self.assertRaises(type(error)):
                    device_state(Source.MIC)
