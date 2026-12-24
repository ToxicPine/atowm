import asyncio
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from atowm_action.chats import SKILL, Taken, take_back
from atowm_action.codex import Server
from atowm_action.plan import DraftError, Location, Plan, locate, resolve
from atowm_action.projects import git


class Chat(Server):
    """What a server has saved about one chat."""

    def __init__(
        self, waiting: list[str], turns: list[list[dict[str, str]]], *, open: bool = False
    ) -> None:
        self.waiting, self.turns, self.open = waiting, turns, open

    async def call(self, request: dict[str, Any]) -> dict[str, Any]:
        params = request["params"]
        match request["method"]:
            case "thread/queue/list":
                return dict(data=[dict(id=f"q-{key}", clientUserMessageId=key) for key in self.waiting])
            case "thread/turns/list":
                return dict(data=[dict(id=str(n), items=items) for n, items in enumerate(self.turns)])
            case "thread/queue/delete":
                self.waiting.remove(params["queuedSubmissionId"].removeprefix("q-"))
                return dict(deleted=True)
            case "thread/resume" if self.open:
                raise ValueError("thread already has an active writer")
            case "thread/revert":
                self.turns = self.turns[: int(params["beforeTurnId"])]
        return {}


def message(key: str) -> dict[str, str]:
    return dict(type="userMessage", clientId=key)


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
                Plan(path, detail, base, "Fix it").stage("ours", {}, lambda _: "chat")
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
            patch("atowm_action.plan.submit", side_effect=[TimeoutError("offline"), None]),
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
                plan.stage("ours", {}, lambda _: "chat")
            remote.rename(offline)
            folder.rmdir()
            git(root, "update-ref", "-d", "refs/remotes/origin/main")
            cwd, _ = plan.stage("ours", {}, lambda _: "chat")
            self.assertEqual((cwd / "file").read_text(), "updated")
            branches = git(root, "branch", "--format=%(refname:short)", "--list", "atowm/*")
            assert plan.tree
            self.assertEqual(branches.splitlines(), [f"atowm/{plan.tree.task_id}"])

    def test_only_our_own_unanswered_request_is_taken_back(self) -> None:
        def empty(chat: Chat) -> bool:
            asyncio.run(take_back(chat, "chat", "ours"))
            return not chat.waiting and not chat.turns

        self.assertTrue(empty(Chat([], [])))
        self.assertTrue(empty(Chat(["ours"], [])))
        self.assertTrue(empty(Chat([], [[message("ours")]])))
        answer = dict(type="agentMessage")
        for waiting, turns in (
            (["theirs"], []),
            (["ours", "theirs"], []),
            ([], [[message("theirs")]]),
            ([], [[message("ours"), answer]]),
            ([], [[message("ours")], [message("theirs")]]),
            ([], [[]]),
        ):
            chat = Chat(list(waiting), list(turns))
            with self.subTest(waiting=waiting, turns=turns), self.assertRaises(Taken):
                empty(chat)
            self.assertEqual((chat.waiting, chat.turns), (waiting, turns))
        with self.assertRaises(Taken):
            empty(Chat([], [[message("ours")]], open=True))
