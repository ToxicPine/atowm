import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from atowm_action.chats import SKILL
from atowm_action.plan import DraftError, Location, Plan, locate, resolve
from atowm_action.projects import git
from atowm_action.terminal import START, Attachment, Pending


class TakeAction(unittest.TestCase):
    def test_missing_folder_falls_back_to_one_that_exists(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            current = Path(tmp).resolve()
            previous = current / "project"
            previous.mkdir()
            gone = Location("~atowm-no-such-user-84/code", False, "")
            path, detail, base = resolve(gone, current, [], previous)
            self.assertEqual((path, base), (previous, None))
            previous.rmdir()
            # A folder disappearing after preview must never silently redirect a launch.
            with self.assertRaises(ValueError):
                Plan(path, detail, base, "Fix it").stage({})
            self.assertEqual(resolve(gone, current, [], previous)[0], current)

    def test_project_lookup_rejects_ambiguous_names_and_missing_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            current = home / "one" / "project"
            sibling = current.with_name("Example")
            other = home / "two" / "example"
            for folder in (current, sibling, other):
                folder.mkdir(parents=True)
            with patch("atowm_action.plan.HOME", home):
                self.assertEqual(locate("example", current, []), sibling)
                alias = home / "example"
                alias.symlink_to(sibling)
                self.assertEqual(locate("example", current, [str(sibling), str(alias)]), sibling)
                with self.assertRaisesRegex(ValueError, "Several folders"):
                    locate("example", current, [str(sibling), str(other)])
                with self.assertRaisesRegex(ValueError, "Directory not found"):
                    locate("missing", current, [str(sibling)])
                with self.assertRaisesRegex(ValueError, "local directory"):
                    locate("ssh://dev/project", current, [])

    def test_broken_repository_is_not_treated_as_a_regular_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            current = Path(tmp).resolve()
            git(current, "init", "-q")
            (current / ".git/config").write_text("invalid config line\n")
            with self.assertRaisesRegex(ValueError, "config"):
                resolve(Location("", False, ""), current, [], current)

    def test_skill_names_leave_punctuation_out(self) -> None:
        self.assertEqual(SKILL.findall("Run ($demo:Go), then $check-build."), ["demo:Go", "check-build"])

    def test_remote_checkout_fetches_at_submit_and_survives_an_offline_staging_retry(self) -> None:
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("atowm_action.projects.HOME", Path(tmp).resolve()),
            patch("atowm_action.plan.run"),
            patch("atowm_action.plan.stage", side_effect=[TimeoutError("offline"), (str(uuid4()), [])]),
        ):
            root = Path(tmp).resolve() / "repo"
            root.mkdir()
            git(root, "init", "-q", "-b", "main")
            commit = ("-c", "user.name=Test", "-c", "user.email=a@b", "commit", "-qm", "Update")
            git(root, *commit, "--allow-empty")
            remote = root.parent / "server"
            git(root, "clone", "-q", ".", str(remote))
            git(root, "remote", "add", "origin", str(remote))
            git(root, "fetch", "-q", "origin")
            folder = root / "lib"
            folder.mkdir()
            with self.assertRaisesRegex(DraftError, "containing lib"):
                resolve(Location("", True, "main"), folder, [], folder)

            # The local and remote bases share a display name. Only the remote
            # can gain a missing subfolder between preview and submission.
            git(root, "branch", "origin/main")
            local = resolve(Location("", True, "refs/heads/origin/main"), root, [], root)
            offline = remote.rename(root.parent / "offline")
            upstream = resolve(Location("", True, "refs/remotes/origin/main"), folder, [], folder)
            self.assertNotEqual(local[1], upstream[1])
            plan = Plan(*upstream, "Fix it")
            offline.rename(remote)
            (remote / "lib").mkdir()
            (remote / "lib/file").write_text("updated")
            git(remote, "add", ".")
            git(remote, *commit)
            with self.assertRaisesRegex(ValueError, "offline"):
                plan.stage({})
            remote.rename(offline)
            folder.rmdir()
            git(root, "update-ref", "-d", "refs/remotes/origin/main")
            cwd, _, _ = plan.stage({})
            self.assertEqual((cwd / "file").read_text(), "updated")
            branches = git(root, "branch", "--format=%(refname:short)", "--list", "atowm/*")
            assert plan.tree
            self.assertEqual(branches.splitlines(), [f"atowm/{plan.tree.task_id}"])

    def test_only_a_loaded_tui_can_start_the_staged_turn_once(self) -> None:
        target, other = str(uuid4()), str(uuid4())
        pending = Pending(target, [dict(type="skill", name="fix", path="/fix")])

        def resume(thread: str) -> Attachment:
            client = Attachment(pending)
            client.outgoing(dict(id=1, method="thread/resume", params=dict(threadId=thread)))
            client.switched(dict(id=1, result=dict(thread=dict(id=thread))))
            return client

        def start() -> dict:
            return dict(
                id=2,
                method="turn/start",
                params=dict(threadId=target, input=[dict(type="text", text=START)], model="chosen"),
            )

        with self.assertRaises(ValueError):
            resume(other).outgoing(start())
        client = resume(target)
        request = start()
        self.assertTrue(client.outgoing(request))
        self.assertEqual(request["params"], dict(threadId=target, input=pending.skills, model="chosen"))
        # A disconnect before the reply must not replay the staged work.
        with self.assertRaises(ValueError):
            resume(target).outgoing(start())
        client.outgoing(dict(id=3, method="thread/start"))
        client.switched(dict(id=3, result=dict(thread=dict(id=other))))
        self.assertEqual(client.session, other)
