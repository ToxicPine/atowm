import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from atowm.autocomplete import Autocomplete
from atowm.projects import git
from atowm.workspaces.action import DraftError, Preparation, locate, parse
from atowm.workspaces.action_server import SKILL, ActionOptions
from atowm.workspaces.action_terminal import START, Attachment, Pending


class TakeAction(unittest.TestCase):
    def setUp(self) -> None:
        self.launch = Preparation(ActionOptions())

    def test_missing_inference_reuses_only_a_live_folder_and_never_an_old_prompt(self) -> None:
        response = dict(
            folder="/missing", ambiguous=False, fresh=False, base="", suffix="", confidence=0
        )
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("atowm.autocomplete.run", return_value=json.dumps(response)) as model,
        ):
            current = Path(tmp).resolve()
            previous = current / "project"
            previous.mkdir()
            engine = Autocomplete()
            self.assertEqual(self.launch.infer("First", current, engine).folder, current)
            model.return_value = json.dumps({**response, "folder": "~atowm-no-such-user-84/code"})
            plan = self.launch.infer("/plan Second", current, engine, previous)
            self.assertEqual(plan.folder, previous)
            self.assertEqual(plan.prompt, "Make a plan without changing files. Second")
            previous.rmdir()
            # A folder disappearing after preview must never silently redirect a launch.
            with self.assertRaises(ValueError):
                self.launch.prepare(plan)
            self.assertEqual(self.launch.infer("Third", current, engine, previous).folder, current)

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
                alias = home / "example"
                alias.symlink_to(sibling)
                self.assertEqual(locate("example", current, [str(sibling), str(alias)]), sibling)
                with self.assertRaisesRegex(ValueError, "Several folders"):
                    locate("example", current, [str(sibling), str(other)])
                with self.assertRaisesRegex(ValueError, "Directory not found"):
                    locate("missing", current, [str(sibling)])
                with self.assertRaisesRegex(ValueError, "local directory"):
                    locate("ssh://dev/project", current, [])

    def test_explicit_location_bypasses_an_unavailable_or_ambiguous_model(self) -> None:
        engine = Autocomplete()
        with tempfile.TemporaryDirectory() as tmp, patch("atowm.autocomplete.run") as model:
            current = Path(tmp).resolve()
            model.return_value = json.dumps(
                dict(folder="", ambiguous=True, fresh=True, base="", suffix="", confidence=0)
            )
            with self.assertRaisesRegex(DraftError, "one project"):
                self.launch.infer("Fix it", current, engine)
            model.side_effect = TimeoutError
            plan = self.launch.infer("/here Fix it", current, engine)
            self.assertEqual((plan.folder, plan.base, plan.prompt), (current, None, "Fix it"))

    def test_broken_repository_is_not_treated_as_a_regular_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            current = Path(tmp).resolve()
            git(current, "init", "-q")
            (current / ".git/config").write_text("invalid config line\n")
            with self.assertRaisesRegex(ValueError, "config"):
                self.launch.infer("/here Fix it", current, Autocomplete())

    def test_leading_commands_leave_paths_and_skill_punctuation_intact(self) -> None:
        self.assertEqual(parse("/tmp check the logs"), (set(), "/tmp check the logs"))
        for draft in ("/worktree /here Fix it", "/review /worktree", "/reveiw", "/"):
            with self.assertRaises(DraftError):
                parse(draft)
        self.assertEqual(SKILL.findall("Run ($demo:Go), then $check-build."), ["demo:Go", "check-build"])

    def test_remote_checkout_fetches_at_submit_and_survives_an_offline_staging_retry(self) -> None:
        response = dict(folder="", ambiguous=False, fresh=True, base="main", suffix="", confidence=0)
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("atowm.projects.HOME", Path(tmp).resolve()),
            patch("atowm.workspaces.action.run"),
            patch("atowm.autocomplete.run", return_value=json.dumps(response)) as model,
            patch(
                "atowm.workspaces.action.stage",
                side_effect=[TimeoutError("offline"), (str(uuid4()), [])],
            ),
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
                self.launch.infer("Fix it", folder, Autocomplete())

            # The local and remote bases share a display name. Only the remote
            # can gain a missing subfolder between preview and submission.
            git(root, "branch", "origin/main")
            model.return_value = json.dumps({**response, "base": "refs/heads/origin/main"})
            local = self.launch.infer("Fix it", root, Autocomplete())
            model.return_value = json.dumps({**response, "base": "refs/remotes/origin/main"})
            offline = remote.rename(root.parent / "offline")
            plan = self.launch.infer("Fix it", folder, Autocomplete())
            self.assertNotEqual(local.detail, plan.detail)
            offline.rename(remote)
            (remote / "lib").mkdir()
            (remote / "lib/file").write_text("updated")
            git(remote, "add", ".")
            git(remote, *commit)
            with self.assertRaisesRegex(ValueError, "offline"):
                self.launch.prepare(plan)
            remote.rename(offline)
            folder.rmdir()
            git(root, "update-ref", "-d", "refs/remotes/origin/main")
            task = self.launch.prepare(plan).task
            self.assertEqual((Path(task.cwd) / "file").read_text(), "updated")
            branches = git(root, "branch", "--format=%(refname:short)", "--list", "atowm/*")
            self.assertEqual(branches.splitlines(), [f"atowm/{task.id}"])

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
