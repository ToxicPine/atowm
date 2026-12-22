import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from atowm.workspaces.action import infer, locate


class TakeAction(unittest.TestCase):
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
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("atowm.workspaces.action.bridge", return_value=response),
        ):
            current = Path(tmp).resolve()
            with self.assertRaisesRegex(ValueError, "one project"):
                infer("Fix it", current, [])
            plan = infer("/here Fix it", current, [])
            self.assertEqual((plan.folder, plan.base, plan.suffix), (current, None, ""))
            response["confidence"] = 0.99
            plan = infer("/here Fix it", current, [])
            self.assertEqual((plan.prompt, plan.suffix), ("Fix it", " and deploy"))
            with self.assertRaisesRegex(ValueError, "either"):
                infer("/worktree /here Fix it", current, [])
