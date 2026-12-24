import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from atowm_action import projects
from atowm_action.projects import Project, RemoteBranch, WorktreeBase


class Projects(unittest.TestCase):
    def test_git_timeout_does_not_fall_back_to_a_plain_directory(self) -> None:
        timeout = subprocess.TimeoutExpired("git", 10)
        with patch("atowm_action.projects.subprocess.run", side_effect=timeout) as run:
            with self.assertRaisesRegex(TimeoutError, "Git timed out"):
                Project.inspect(Path.cwd())
            self.assertEqual(run.call_args.kwargs["timeout"], 10)

    def test_notification_does_not_expose_git_credentials(self) -> None:
        detail = "fatal: Authentication failed for 'https://user:secret@host/repo'"
        with patch.object(projects, "git", side_effect=ValueError(detail)):
            with self.assertRaisesRegex(ValueError, "Check Git credentials") as error:
                RemoteBranch("origin", "main").fetch(Path.cwd())
        self.assertNotIn("secret", str(error.exception))


class WorktreeBases(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.enterContext(patch.object(projects, "HOME", self.home))
        self.remote = self.home / "server"
        self.repo = self.home / "local"
        self.git(self.home, "init", "-q", "-b", "main", str(self.remote))
        self.first = self.commit()
        self.git(self.home, "clone", "-q", str(self.remote), str(self.repo))

    def git(self, path: Path, *args: str) -> str:
        return subprocess.check_output(["git", "-C", str(path), *args], text=True).strip()

    def create(self, project: Project, base: WorktreeBase, name: str) -> Path:
        return project.create_worktree(base, name).path

    def commit(self) -> str:
        self.git(
            self.remote,
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.org",
            "commit",
            "-qm",
            "update",
            "--allow-empty",
        )
        return self.git(self.remote, "rev-parse", "HEAD")

    def test_local_is_offline_and_remote_always_fetches_the_latest_commit(self) -> None:
        self.git(self.repo, "remote", "rename", "origin", "team/fork")
        self.git(self.repo, "branch", "-m", "topic")
        project = Project.inspect(self.repo)
        tracking = "refs/remotes/team/fork/main"
        remote = RemoteBranch("team/fork", "main")
        self.assertEqual(project.tracking, {remote: tracking})
        latest = self.commit()
        self.remote.rename(self.home / "offline")
        local = self.create(project, "refs/heads/topic", "local")
        self.assertEqual(self.git(local, "rev-parse", "HEAD"), self.first)
        with self.assertRaisesRegex(ValueError, "team/fork/main"):
            self.create(project, remote, "retry")
        self.assertFalse(projects.worktree_path("retry").exists())
        self.assertNotIn("refs/heads/atowm/retry", Project.inspect(self.repo).branches)
        (self.home / "offline").rename(self.remote)
        fresh = self.create(project, remote, "retry")
        self.assertEqual(self.git(fresh, "rev-parse", "HEAD"), latest)
        self.assertEqual(self.git(self.repo, "rev-parse", "HEAD"), self.first)
        self.assertEqual(self.git(self.repo, "rev-parse", tracking), latest)
        again = self.create(project, remote, "again")
        self.assertEqual(self.git(again, "rev-parse", "HEAD"), latest)

    def test_custom_fetch_mapping_does_not_alias_a_server_only_head(self) -> None:
        self.git(self.remote, "branch", "release/topic")
        latest = self.commit()
        self.git(self.remote, "branch", "topic")
        self.git(
            self.repo, "config", "remote.origin.fetch", "+refs/heads/release/*:refs/remotes/origin/*"
        )
        self.git(self.repo, "fetch", "-q", "origin")
        project = Project.inspect(self.repo)
        ref = "refs/remotes/origin/topic"
        upstream = RemoteBranch("origin", "release/topic")
        self.assertEqual(project.tracking[upstream], ref)
        self.assertEqual(project.resolve_base(ref), upstream)
        unmapped = RemoteBranch("origin", "topic")
        tracked = self.create(project, upstream, "tracked")
        direct = self.create(project, unmapped, "direct")
        self.assertEqual(self.git(tracked, "rev-parse", "HEAD"), self.first)
        self.assertEqual(self.git(direct, "rev-parse", "HEAD"), latest)
        self.assertEqual(self.git(self.repo, "rev-parse", ref), self.first)
        self.assertFalse(self.git(self.repo, "for-each-ref", "refs/atowm/fetch"))
        self.git(self.repo, "config", "--add", "remote.origin.fetch", "^refs/heads/release/*")
        changed = Project.inspect(self.repo)
        self.assertNotIn(upstream, changed.tracking)

    def test_deleted_remote_never_uses_the_old_commit_or_same_named_local_branch(self) -> None:
        project = Project.inspect(self.repo)
        self.git(self.remote, "switch", "-qc", "draft")
        self.git(self.remote, "branch", "-D", "main")
        with self.assertRaises(projects.MissingBase):
            self.create(project, RemoteBranch("origin", "main"), "deleted")
        self.assertFalse(projects.worktree_path("deleted").exists())
        with self.assertRaisesRegex(ValueError, "Branch already exists"):
            project.branches.append("refs/heads/atowm/taken")
            self.create(project, "refs/heads/main", "taken")
        with self.assertRaisesRegex(ValueError, "unavailable"):
            self.create(project, "refs/remotes/origin/main", "invalid")

    def test_resolve_base_rejects_ambiguous_names_and_does_not_guess_revisions(self) -> None:
        self.git(self.repo, "branch", "origin/main")
        project = Project.inspect(self.repo)
        self.assertEqual(project.resolve_base(), "refs/heads/main")
        self.assertEqual(project.resolve_base("main"), "refs/heads/main")
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            project.resolve_base("origin/main")
        self.assertEqual(project.resolve_base("refs/heads/origin/main"), "refs/heads/origin/main")
        self.assertEqual(
            project.resolve_base("refs/remotes/origin/main"), RemoteBranch("origin", "main")
        )
        with self.assertRaisesRegex(ValueError, "existing base"):
            project.resolve_base("main~1")

    def test_nested_remote_validates_fetched_commit_and_reuses_only_its_own_tree(self) -> None:
        subdir = Path("packages/with spaces")
        folder = self.repo / subdir
        folder.mkdir(parents=True)
        project = Project.inspect(folder)
        with self.assertRaisesRegex(ValueError, "containing packages"):
            project.resolve_base("main")
        base = project.resolve_base("origin/main")
        with self.assertRaisesRegex(ValueError, "containing packages"):
            project.create_worktree(base, "nested")
        self.assertFalse(projects.worktree_path("nested").exists())
        self.assertNotIn("refs/heads/atowm/nested", Project.inspect(self.repo).branches)

        (self.remote / subdir).mkdir(parents=True)
        (self.remote / subdir / "file").touch()
        self.git(self.remote, "add", ".")
        latest = self.commit()
        tree = project.create_worktree(base, "nested")
        self.remote.rename(self.home / "offline")
        self.assertEqual(tree.source_root, self.repo)
        self.assertEqual(tree.cwd(), tree.path / subdir)
        self.assertEqual(self.git(tree.cwd(), "rev-parse", "HEAD"), latest)
        self.git(tree.path, "switch", "--detach", "-q")
        with self.assertRaisesRegex(ValueError, "saved worktree changed"):
            tree.cwd()

    def test_retry_rejects_subdirectory_redirected_outside_checkout(self) -> None:
        folder = self.remote / "lib"
        folder.mkdir()
        (folder / "file").touch()
        self.git(self.remote, "add", ".")
        self.commit()
        project = Project.inspect(folder)
        tree = project.create_worktree(project.resolve_base(), "local")
        (tree.path / "lib").rename(tree.path / "old")
        (tree.path / "lib").symlink_to(folder)
        with self.assertRaisesRegex(ValueError, "outside the checkout"):
            tree.cwd()
