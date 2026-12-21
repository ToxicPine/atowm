import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from atowm.projects import Project, linked_head, matches


class Projects(unittest.TestCase):
    def test_git_timeout_does_not_fall_back_to_a_plain_directory(self) -> None:
        timeout = subprocess.TimeoutExpired("git", 10)
        with patch("atowm.projects.subprocess.run", side_effect=timeout) as run:
            with self.assertRaisesRegex(TimeoutError, "Git timed out"):
                Project.inspect(Path.cwd())
            self.assertEqual(run.call_args.kwargs["timeout"], 10)

    def test_failed_worktree_probe_does_not_mean_absent(self) -> None:
        for reason in ("fatal: cannot change to directory", "fatal: detected dubious ownership"):
            with (
                patch("atowm.projects.git", side_effect=ValueError(reason)),
                self.assertRaises(ValueError),
            ):
                linked_head("/checkout")

    def test_search(self) -> None:
        paths = ["/dev/data/API", "/dev/data", "/dev/Keyboard", "/dev/keybindings"]
        self.assertEqual(matches(paths, ""), paths)
        self.assertEqual(matches(paths, "kybd"), paths[2:])
        self.assertEqual(matches(paths, "data"), [paths[1], paths[0]])
        self.assertEqual(matches(paths, "DATA/ap"), paths[:1])
        self.assertEqual(matches(paths, "missing"), [])

    def test_git_and_plain_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp).resolve() / "a project ' with spaces"
            path.mkdir()
            self.assertEqual(Project.inspect(path).branches, [])
            self.assertIsNone(linked_head(str(path)))
            subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(path),
                    "-c",
                    "user.name=Test",
                    "-c",
                    "user.email=test@example.org",
                    "commit",
                    "-qm",
                    "first",
                    "--allow-empty",
                ],
                check=True,
            )
            p = Project.inspect(path)
            self.assertEqual(p.checkout("current", None, ""), path)
            self.assertEqual(p.branches, ["refs/heads/main"])
            home = path.parent
            state = home / ".local" / "state"
            with patch.dict(os.environ, HOME=str(home), XDG_STATE_HOME=str(state)):
                tree = p.checkout("new", p.branches[0], "abc")
            self.assertEqual(tree, home / ".atowm" / "worktrees" / "abc")
            self.assertIsNone(linked_head(str(path)))
            head = linked_head(str(tree))
            assert head is not None
            self.assertEqual(head.read_text().strip(), "ref: refs/heads/atowm/abc")
            p = Project.inspect(path)
            self.assertEqual(p.checkout("existing", str(tree), ""), tree)
            with self.assertRaisesRegex(ValueError, "Branch already exists.*atowm/abc"):
                p.checkout("new", "refs/heads/main", "abc")
            self.assertEqual(
                subprocess.check_output(["git", "-C", str(tree), "branch", "--show-current"]).strip(),
                b"atowm/abc",
            )
            with self.assertRaises(ValueError):
                p.checkout("new", "--help", "other")

            old = state / "atowm" / "worktrees" / "previous"
            subprocess.run(
                ["git", "-C", str(path), "worktree", "add", "-qb", "previous", str(old)], check=True
            )
            self.assertEqual(Project.inspect(path).checkout("existing", str(old), ""), old)
