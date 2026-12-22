import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from atowm.autocomplete import Autocomplete
from atowm.workspaces.action import infer, locate, prepare
from atowm.workspaces.action_terminal import Attachment, Pending


class TakeAction(unittest.TestCase):
    def test_missing_inference_reuses_only_a_live_folder_and_never_an_old_prompt(self) -> None:
        response = dict(folder="/missing", ambiguous=False, fresh=False, base="", suffix="", confidence=0)
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("atowm.autocomplete.run", return_value=json.dumps(response)),
        ):
            current = Path(tmp).resolve()
            previous = current / "project"
            previous.mkdir()
            engine = Autocomplete()
            self.assertEqual(infer("First", current, [], engine).folder, current)
            plan = infer("/plan Second", current, [], engine, previous)
            self.assertEqual(plan.folder, previous)
            self.assertEqual(plan.prompt, "Make a plan without changing files. Second")
            previous.rmdir()
            # A folder disappearing after preview must never silently redirect a launch.
            with self.assertRaises(ValueError):
                prepare(plan)
            self.assertEqual(infer("Third", current, [], engine, previous).folder, current)

    def test_project_lookup_rejects_ambiguous_names_and_missing_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            current = home / "one" / "project"
            sibling = current.with_name("Example")
            other = home / "two" / "example"
            for folder in (current, sibling, other):
                folder.mkdir(parents=True)
            with patch("atowm.workspaces.action.HOME", home):
                self.assertEqual(locate("example", current, []), sibling)
                with self.assertRaisesRegex(ValueError, "Several folders"):
                    locate("example", current, [str(sibling), str(other)])
                with self.assertRaisesRegex(ValueError, "Directory not found"):
                    locate("missing", current, [str(sibling)])
                with self.assertRaisesRegex(ValueError, "local directory"):
                    locate("ssh://dev/project", current, [])

    def test_explicit_checkout_wins_and_uncertain_text_is_never_submitted(self) -> None:
        response = dict(
            folder="/missing",
            ambiguous=True,
            fresh=True,
            base="main",
            suffix=" and deploy",
            confidence=0.84,
        )
        autocomplete = Autocomplete()
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("atowm.autocomplete.run", side_effect=lambda *a, **kw: json.dumps(response)),
        ):
            current = Path(tmp).resolve()
            with self.assertRaisesRegex(ValueError, "one project"):
                infer("Fix it", current, [], autocomplete)
            plan = infer("/here Fix it", current, [], autocomplete)
            self.assertEqual((plan.folder, plan.base, plan.suffix), (current, None, ""))
            response["confidence"] = 0.99
            plan = infer("/here Fix it", current, [], autocomplete)
            self.assertEqual((plan.prompt, plan.suffix), ("Fix it", " and deploy"))
            with self.assertRaisesRegex(ValueError, "either"):
                infer("/worktree /here Fix it", current, [], autocomplete)

    def test_only_a_loaded_tui_can_start_the_staged_turn_once(self) -> None:
        pending = Pending("target", [])
        ready = dict(method="skills/list")

        def resume(thread: str) -> Attachment:
            client = Attachment(pending)
            client.outgoing(dict(id=1, method="thread/resume", params=dict(threadId=thread)))
            self.assertIsNone(client.outgoing(ready))
            client.incoming(dict(id=1, result=dict(thread=dict(id=thread))))
            return client

        self.assertIsNone(resume("other").outgoing(ready))
        client = resume("target")
        self.assertIsNone(client.outgoing(dict(method="thread/turns/list")))
        start = json.loads(client.outgoing(ready) or "{}")
        self.assertEqual(start["method"], "turn/start")
        self.assertEqual(start["params"], dict(threadId="target", input=[]))
        # Reconnecting after sending but before a reply must not replay work.
        self.assertIsNone(resume("target").outgoing(ready))
