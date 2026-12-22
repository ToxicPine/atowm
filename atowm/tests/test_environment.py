import socket
import tempfile
import unittest
from pathlib import Path

from atowm.environment import HOME, Environment
from atowm.settings import Settings


class Startup(unittest.TestCase):
    def setUp(self) -> None:
        runtime = self.enterContext(tempfile.TemporaryDirectory())
        listener = self.enterContext(socket.socket(socket.AF_UNIX))
        path = str(Path(runtime) / "sway")
        listener.bind(path)
        self.variables = {"XDG_RUNTIME_DIR": runtime, "SWAYSOCK": path, "PATH": "/bin"}

    def test_flags_and_state_directory(self) -> None:
        plain = Environment.read(self.variables)
        self.assertEqual(plain.state, HOME / ".local/state/atowm")
        self.assertFalse(plain.nested or plain.login_animation)
        flagged = Environment.read(
            {**self.variables, "XDG_STATE_HOME": "/s", "ATOWM_NESTED": "1", "ATOWM_LOGIN_ANIMATION": "1"}
        )
        self.assertEqual(flagged.state, Path("/s/atowm"))
        self.assertTrue(flagged.nested and flagged.login_animation)
        # Applications inherit the session, without replaying its entrance.
        self.assertEqual(
            flagged.applications, {**self.variables, "XDG_STATE_HOME": "/s", "ATOWM_NESTED": "1"}
        )

    def test_refuse_an_unusable_session(self) -> None:
        for name, value in (
            ("XDG_RUNTIME_DIR", ""),
            ("XDG_RUNTIME_DIR", "/missing"),
            ("SWAYSOCK", ""),
            ("SWAYSOCK", "/dev/null"),
            ("XDG_STATE_HOME", "relative"),
            ("ATOWM_NESTED", "yes"),
        ):
            with self.subTest(name=name, value=value), self.assertRaisesRegex(ValueError, name):
                Environment.read({**self.variables, name: value})

    def test_refuse_unusable_settings(self) -> None:
        with tempfile.NamedTemporaryFile("w+") as file:
            for text, message in (
                ("[]", "settings must be an object"),
                ('{"autocomplete": {"model": "  "}}', "model and reasoning effort"),
                ('{"autocomplete": {"minConfidence": 1.1}}', "confidence must be between"),
                ('{"autocomplete": {"timeoutSeconds": 0}}', "debounce or timeout"),
                ('{"clipboard": {"enable": "false"}}', "settings.clipboard.enable must be bool"),
                ('{"clipboard": {"limit": true}}', "settings.clipboard.limit must be int"),
                ('{"clipboard": {"size": 1}}', "settings.clipboard has unknown fields: size"),
                ('{"topBar": {"clock": []}}', "settings.topBar.clock must be an object"),
                ('{"notifications": {"limit": 1}}', "Invalid notification count"),
            ):
                file.seek(0)
                file.truncate()
                file.write(text)
                file.flush()
                with self.subTest(text=text), self.assertRaisesRegex(ValueError, message) as refused:
                    Settings.load(Path(file.name), nested=False)
                self.assertIn(file.name, str(refused.exception))
