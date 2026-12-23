"""Real Sway, Kitty, private Codex app-server and TUI with a local Responses fixture."""

import json
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from atowm.autocomplete import Autocomplete
from atowm.codex.client import Server, SignedOut
from atowm.environment import Environment
from atowm.reading import Absent, Ready
from atowm.session import sway
from atowm.session.shell import Shell
from atowm.settings import Settings
from atowm.theme import load_theme
from atowm.workspaces.action_remote import RemotePreparation
from atowm.workspaces.action_server import ActionOptions, stage
from atowm.workspaces.action_terminal import START
from atowm.workspaces.composer import TakeAction
from atowm_viewer import Target
from desktop import keys, pump

home = Path.home()
project = home / "src" / "example"
project.mkdir(parents=True)
subprocess.run(["git", "init", "-q", "-b", "main", str(project)], check=True)
local = project / ".agents/skills/repo-check"
local.mkdir(parents=True)
(local / "SKILL.md").write_text(
    "---\nname: repo-check\ndescription: Check this repository\n---\nVerify the repository layout.\n"
)
subprocess.run(["git", "-C", str(project), "add", ".agents"], check=True)
subprocess.run(
    [
        "git",
        "-C",
        str(project),
        "-c",
        "user.name=Test",
        "-c",
        "user.email=a@b",
        "commit",
        "-qm",
        "Initial",
    ],
    check=True,
)
previews: list[bytes] = []
runs: list[bytes] = []
finish = threading.Event()
prompt = "Fix the flaky test in example"
suggestion = " and rerun the suite"


class Responses(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        request = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/reject/responses":
            self.send_error(401, "Unauthorized")
            return
        if json.loads(request)["model"] == "gpt-6.2-astra":
            previews.append(request)
            folder = "example" if prompt.encode() in request else ""
            answer = json.dumps(
                dict(
                    folder="unknown" if b"example repo" in request else folder,
                    fresh=True,
                    base="main",
                    ambiguous=False,
                    suffix=suggestion,
                    confidence=0.97,
                )
            )
        else:
            runs.append(request)
            # Exercise both sidebar states, even on a very fast local server.
            if not finish.wait(30):
                raise TimeoutError("Desktop did not observe the running turn")
            answer = "Done"
        item = dict(
            type="message",
            id="msg_1",
            role="assistant",
            content=[dict(type="output_text", text=answer, annotations=[])],
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for event in [
            dict(type="response.created", response=dict(id="resp_1")),
            dict(type="response.output_item.done", item=item, output_index=0),
            dict(
                type="response.completed", response=dict(id="resp_1", status="completed", output=[item])
            ),
        ]:
            self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())


server = HTTPServer(("127.0.0.1", 0), Responses)
threading.Thread(target=server.serve_forever, daemon=True).start()
codex = home / "action-home"
preview = home / "preview-home"
preview.mkdir()
skill = codex / "skills" / "check-build"
skill.mkdir(parents=True)
(skill / "SKILL.md").write_text(
    "---\nname: check-build\ndescription: Check build results\n---\nInspect the build log for failures.\n"
)
(codex / "config.toml").write_text(f"""
model_provider = "fixture"
model = "gpt-6.2-sol"
sandbox_mode = "workspace-write"
check_for_update_on_startup = false
[model_providers.fixture]
name = "fixture"
base_url = "http://127.0.0.1:{server.server_port}/v1"
wire_api = "responses"
[projects."{home}/.atowm/worktrees/abcdef123456"]
trust_level = "trusted"
""")
(codex / "work.config.toml").write_text('model = "gpt-6-luna"\n')
preview_config = f'notify = ["touch", "{home}/preview-notified"]\n' + (codex / "config.toml").read_text()
action = ActionOptions(enable=True, codexHome=str(codex), profile="work")
# An explicit cwd on thread/start can silently trust a repository in workspace-write mode.
call = Server.call


async def lose_reply(server: Server, request: dict[str, object]) -> dict[str, object]:
    result = await call(server, request)
    if request["method"] == "thread/name/set":
        raise ConnectionError("Lost the final staging reply")
    return result


with patch.object(Server, "call", lose_reply):
    try:
        stage(project, "Leave this request staged", action)
    except ConnectionError:
        pass
    else:
        raise AssertionError("Staging succeeded without its final reply")
archived = codex / "archived_sessions"
assert any("Leave this request staged" in p.read_text() for p in archived.glob("*.jsonl"))
assert not runs
assert str(project) not in (codex / "config.toml").read_text()
with (codex / "config.toml").open("a") as config:
    config.write(f'[projects."{project}"]\ntrust_level = "trusted"\n')
load_theme()
env = Environment.read()
sway.use(env.compositor)
options = Autocomplete(
    model="gpt-6.2-astra", reasoningEffort="medium", debounceMs=300, codexHome=str(preview)
)
shell = Shell(env.runtime, env, Settings(autocomplete=options, take_action=action))
try:
    home_task = shell.current
    shell.catalogue.projects.append(str(project))
    assert shell.codex_access is not None
    access = shell.codex_access
    # Only the action home has a provider. No dialog or new probe on a blocked shortcut.
    pump(lambda: isinstance(access.current, Absent), "Missing sign-in state", timeout=20)
    shortcut = ("-M", "logo", "-M", "shift", "-k", "a", "-m", "shift", "-m", "logo")
    with patch.object(access, "refresh") as refresh, patch.object(Autocomplete, "complete") as complete:
        keys(*shortcut)
        pump(lambda: shell.codex_notice, "Missing sign-in notification")
        notice = shell.notifications.feed.history[shell.codex_notice]
        assert "signed out of Codex" in notice.title
        assert f"CODEX_HOME={preview} atowm-action-codex login" in notice.body
        keys(*shortcut)
        assert shell.prompt is None and shell.codex_notice == notice.id
        refresh.assert_not_called()
        complete.assert_not_called()
    (preview / "config.toml").write_text(preview_config)
    pump(lambda: isinstance(access.current, Ready), "Sign-in missed before opening", timeout=20)
    assert shell.prompt is None and notice.id not in shell.notifications.feed.history
    keys(*shortcut)
    assert isinstance(shell.prompt, TakeAction)
    dialog = shell.prompt
    (preview / "config.toml").unlink()
    pump(lambda: isinstance(access.current, Absent), "Missing sign-out in dialog", timeout=20)
    assert f"CODEX_HOME={preview} atowm-action-codex login" in (dialog.start.get_tooltip_text() or "")
    assert dialog.path.get_text() == "~"
    assert "F5" not in dialog.hints.get_text()
    assert "CODEX_HOME" not in dialog.hints.get_text()
    with patch.object(dialog.access, "check", side_effect=OSError("Account check failed")):
        dialog.access.recheck()
        assert "Checking" not in dialog.hints.get_text()
        pump(lambda: "Account check failed" in (dialog.start.get_tooltip_text() or ""), "Missing error")
        assert "Codex" not in dialog.hints.get_text() and not dialog.start.get_sensitive()
    keys("-k", "Tab")
    assert dialog.window.get_focus() == dialog.close
    with patch.object(dialog.access, "recheck", wraps=dialog.access.recheck) as recheck:
        keys("-k", "F5")
        recheck.assert_not_called()
    keys("-k", "Tab")
    with (
        patch.object(Autocomplete, "complete") as complete,
        patch.object(dialog.preparation, "prepare") as prepare,
    ):
        dialog.buffer.set_text(prompt)
        keys("-k", "Return")
        assert not dialog.start.get_sensitive() and not dialog.preview.latest
        dialog.buffer.set_text("/here " + prompt)
        keys("-k", "Return")
        assert not dialog.start.get_sensitive() and not dialog.error_id
        complete.assert_not_called()
        prepare.assert_not_called()
    # The session monitor observes login without reopening the dialog.
    (preview / "config.toml").write_text(preview_config)
    pump(lambda: dialog.start.get_sensitive(), "Sign-in did not restore Start", timeout=20)
    assert dialog.text() == "/here " + prompt and not previews
    dialog.buffer.set_text("")
    keys("-k", "slash", "-k", "Return")
    assert dialog.text() == "/worktree ", dialog.text()
    keys("$check-b")
    pump(lambda: dialog.matches, "Missing skill", timeout=20)
    keys("-k", "Tab")
    assert dialog.text() == "/worktree $check-build "
    # Submit before the debounce expires. A change of destination must be
    # visible before we can create a checkout or send the request.
    dialog.buffer.insert_at_cursor(prompt)
    dialog.submit()
    assert dialog.start.get_label() == "Start" and not dialog.start.get_sensitive()
    pump(lambda: dialog.plan and dialog.start.get_sensitive(), "Unseen destination", timeout=20)
    assert dialog.start.get_label() == "Start"
    assert json.loads(previews[-1])["reasoning"]["effort"] == "medium"
    assert dialog.path.get_text() == "~/src/example"
    assert "New worktree from main" in dialog.status.get_text()
    assert not runs and not (home / ".atowm/worktrees").exists()
    assert not (home / "preview-notified").exists()
    # Logout after the preview, before a file event can reach GTK.
    draft = dialog.text()
    config = codex / "config.toml"
    provider = config.read_text()
    config.unlink()
    dialog.submit()
    pump(lambda: dialog.error_id and not dialog.busy, "Missing sign-out notification", timeout=20)
    notice = shell.notifications.feed.history[dialog.error_id]
    assert "Sign in to Codex" in notice.body and "401" not in notice.body
    assert f"CODEX_HOME={codex}" in (dialog.start.get_tooltip_text() or "")
    assert dialog.path.get_text() == "~/src/example"
    assert dialog.status.get_text() == "New worktree from main"
    assert dialog.text() == draft and not dialog.start.get_sensitive() and not dialog.suffix
    assert not runs and not (home / ".atowm/worktrees").exists()
    config.write_text(provider)
    pump(lambda: isinstance(dialog.access.current, Ready), "Task sign-in not restored", timeout=20)
    pump(lambda: dialog.suffix, "Draft not restored", timeout=20)
    assert not dialog.error_id
    assert not runs and not (home / ".atowm/worktrees").exists()
    keys(" repo")
    pump(lambda: dialog.suffix, "Missing completion", timeout=20)
    assert dialog.path.get_text() == "~/src/example"
    assert dialog.status.get_text() == "New worktree from main"
    keys(" $repo-")
    pump(lambda: dialog.matches, "Missing destination skill", timeout=20)
    keys("-k", "Return")
    assert dialog.text().endswith("$repo-check ")
    # A sign-out during staging must retain the checkout we already created.
    with (
        patch("atowm.workspaces.action.uid", return_value="abcdef123456"),
        patch("atowm.workspaces.action.stage", side_effect=SignedOut(rejected=True)),
    ):
        keys("-k", "Return")
        pump(lambda: dialog.error_id and not dialog.busy, "Missing sign-out after checkout", timeout=20)
    assert dialog.path.get_text() == "~/.atowm/worktrees/abcdef123456", dialog.path.get_text()
    assert not dialog.start.get_sensitive() and not dialog.suffix
    before = len(previews)
    assert "~/.atowm/worktrees/abcdef123456" in shell.notifications.feed.history[dialog.error_id].body
    keys("-k", "F5")
    pump(lambda: dialog.start.get_sensitive(), "Sign-in did not restore retry", timeout=20)
    assert dialog.start.get_label() == "Start" and len(previews) == before
    # Fail the catalogue write after staging. Retrying must leave one active
    # chat and start exactly one turn in the original worktree.
    with patch.object(shell.catalogue, "file", home):
        keys("-k", "Return")
        pump(
            lambda: any(prompt in p.read_text() for p in archived.glob("*.jsonl")),
            "Chat was not archived",
            timeout=20,
        )
    assert not runs and shell.catalogue.tasks == [home_task]
    assert dialog.start.get_label() == "Start"
    assert dialog.path.get_text() == "~/.atowm/worktrees/abcdef123456"
    keys("-k", "Return")
    pump(lambda: len(shell.catalogue.tasks) == 2, "Workspace did not open", timeout=20)
    task = shell.catalogue.tasks[0]
    assert task.cwd == str(home / ".atowm/worktrees" / task.id)
    pump(lambda: task.working and runs, "Codex did not start", timeout=25)
    assert shell.current is home_task and not shell.output(task)
    assert sway.windows(sway.subtree(task))
    finish.set()
    pump(lambda: task.outcome == "complete", "Codex did not finish")
    assert len(runs) == 1 and runs[0].count((prompt + " repo").encode()) == 1
    assert suggestion.encode() not in runs[0] and START.encode() not in runs[0]
    assert json.loads(runs[0])["model"] == "gpt-6-luna"
    assert b"Inspect the build log for failures" in runs[0]
    assert b"Verify the repository layout" in runs[0]
    assert shell.catalogue.history[0].command == [
        "kitty",
        "--",
        "env",
        f"CODEX_HOME={codex}",
        "atowm-action-codex",
        "--profile=work",
        "resume",
        task.command[-1],
    ]
    assert not (codex / "app-server-daemon").exists()

    # Mirror output loss before GTK handles the staging result. Even /here
    # has a persistent chat by then and must finish the accepted launch.
    shell.open_dialog("take-action", None)
    here = shell.prompt
    assert isinstance(here, TakeAction)
    pump(lambda: here.home is not None, "Current checkout was not resolved")
    with patch.object(Autocomplete, "complete", side_effect=SignedOut()):
        here.buffer.set_text("Check the build")
        here.submit()
        pump(lambda: here.error_id, "Missing sign-out during pending preview")
        assert "signed out of Codex" in shell.notifications.feed.history[here.error_id].body
        assert not here.start.get_sensitive() and here.text() == "Check the build"
    here.buffer.set_text("")
    (preview / "config.toml").write_text(preview_config)
    pump(lambda: here.available, "Could not resume after sign-in", timeout=20)
    here.buffer.set_text("/here Check the build")
    with patch.object(shell, "spawn") as spawn:
        here.submit()
        here.window.destroy()
        here.on_close()
        pump(lambda: spawn.called, "Lost the staged /here launch", timeout=20)
    spawn.assert_called_once()
    launched, argv = spawn.call_args.args
    assert len(shell.catalogue.tasks) == 3 and launched in shell.catalogue.tasks
    assert launched.cwd == home_task.cwd and launched.command[-1] in argv

    # The local account check passes, but the terminal’s first turn gets a 401.
    # A new dialog must pick up that rejection before it sends another draft.
    (codex / "auth.json").write_text(json.dumps({"OPENAI_API_KEY": "fixture"}))
    config.write_text(
        provider.replace("/v1", "/reject").replace(
            "[model_providers.fixture]",
            "[model_providers.fixture]\nrequires_openai_auth = true\nstream_max_retries = 0",
        )
        + f'[projects."{home}"]\ntrust_level = "trusted"\n'
    )
    shell.spawn(*spawn.call_args.args, **spawn.call_args.kwargs)
    pump(lambda: launched.outcome == "failed", "Terminal did not receive the 401", timeout=25)
    pump(lambda: here.access.rejected is not None, "Terminal rejection was not shared")
    assert "Sign in to Codex" in launched.attention
    shell.open_dialog("take-action", None)
    assert shell.prompt is None
    notice = shell.notifications.feed.history[shell.codex_notice]
    assert f"CODEX_HOME={codex}" in notice.body
    # A keyring login need not touch auth.json. Recheck is explicit and never launches a task.
    shell.notifications.invoke(notice.id, "default")
    pump(lambda: isinstance(access.current, Ready), "Could not recheck from notification", timeout=20)
    assert shell.prompt is None and len(shell.catalogue.tasks) == 3

    # Only SSH is substituted. Use the packaged helper, Codex, terminal and
    # report forwarding in a separate login home with its own model settings.
    config.write_text(provider)
    guest = home / "guest"
    repo = guest / "projects with spaces/example"
    shutil.copytree(project, repo)
    guest_config = guest / ".codex/config.toml"
    guest_config.parent.mkdir()
    guest_config.write_text(provider.replace("gpt-6.2-sol", "gpt-6-sol"))
    uri = "ssh://alex@devbox:2222"
    source = uri + str(repo).replace(" ", "%20")
    duplicate = guest / "old/example"
    duplicate.mkdir(parents=True)
    shell.catalogue.projects.extend([source, uri + str(duplicate)])
    shell.open_dialog("take-action", None)
    remote = shell.prompt
    assert isinstance(remote, TakeAction)
    remote.target.set_active_id("custom")
    remote.address.set_text(uri + "/missing")
    remote.connect_target()
    pump(lambda: remote.error_id, "Missing remote folder didn't notify")
    assert not remote.available and "F5" not in remote.hints.get_text()
    with patch.object(remote.preparation, "home") as reconnect:
        keys("-k", "F5")
        reconnect.assert_not_called()
    remote.target.set_active_id("custom")
    remote.address.set_text(uri)
    remote.connect_target()
    remote.buffer.set_text(prompt + ".")
    pump(
        lambda: "Several folders match" in remote.status.get_text(),
        "Missing inline correction",
        timeout=20,
    )
    assert not remote.error_id and not remote.plan
    duplicate.rmdir()
    remote.buffer.set_text(prompt)
    pump(lambda: remote.suffix, "No local preview for remote target", timeout=20)
    assert remote.folder == repo and remote.suffix == suggestion
    assert str(guest).encode() in previews[-1]
    keys("-k", "Tab")
    assert remote.text() == prompt + suggestion
    keys(" $repo-")
    pump(lambda: remote.matches, "Missing remote skill", timeout=20)
    keys("-k", "Tab")
    assert remote.picked["repo-check"].is_relative_to(repo)
    pump(lambda: remote.plan, "No remote checkout preview", timeout=20)
    requests = guest / "requests"
    assert prompt not in requests.read_text() and not (guest / ".atowm/worktrees").exists()
    # Even with a ready preview, F5 cannot initiate a submission.
    with patch.object(remote.preparation, "prepare") as prepare:
        keys("-k", "F5")
        prepare.assert_not_called()
    (guest / "drop-request").touch()
    (guest / "drop-reply").touch()
    remote.submit()
    assert not remote.body.is_sensitive() and remote.start.get_label() == "Start"
    pump(lambda: remote.error_id and not remote.busy, "No lost-request notification", timeout=25)
    assert (guest / "drop-reply").exists() and not (guest / ".atowm/worktrees").exists()
    assert remote.start.is_sensitive() and remote.editor.is_sensitive() and remote.target.is_sensitive()
    assert "F5" not in remote.hints.get_text() and len(shell.catalogue.tasks) == 3
    with patch.object(remote.preparation, "prepare") as prepare:
        keys("-k", "F5")
        prepare.assert_not_called()
    # Only an explicit Start can send the request again. This time the reply is lost.
    remote.submit()
    pump(lambda: not remote.busy, "Lost reply did not unlock the draft", timeout=25)
    assert remote.error_id and remote.start.is_sensitive() and not (guest / "drop-reply").exists()
    # A missing helper while reconnecting cannot disprove the earlier delivery.
    with patch.object(Target, "ssh_args", return_value=["sh", "-c", "exit 127"]):
        remote.submit()
        pump(lambda: not remote.busy, "Failed retry did not finish")
        assert remote.start.is_sensitive()
    (tree,) = (guest / ".atowm/worktrees").iterdir()
    with guest_config.open("a") as file:
        file.write(f'[projects."{tree}"]\ntrust_level = "trusted"\n')
    keys("-k", "Return")
    pump(lambda: len(shell.catalogue.tasks) == 4, "Did not recover staged chat", timeout=20)
    ssh_task = shell.catalogue.tasks[0]
    assert ssh_task.remote and ssh_task.remote.path == str(tree)
    assert shell.catalogue.projects[0] == source and ssh_task.project not in shell.catalogue.projects
    assert shell.current is home_task
    attempts = [
        line for line in requests.read_bytes().splitlines() if json.loads(line)["op"] == "prepare"
    ]
    assert len(attempts) == 3 and len(set(attempts)) == 1
    assert list((guest / ".atowm/worktrees").iterdir()) == [tree]
    pump(lambda: ssh_task.outcome == "complete", "Remote turn did not finish", timeout=25)
    assert len(runs) == 2 and json.loads(runs[-1])["model"] == "gpt-6-sol"
    assert runs[-1].count((prompt + suggestion).encode()) == 1
    assert b"Verify the repository layout" in runs[-1]
    assert shell.catalogue.history[0].command == [
        "on-remote",
        "--cwd",
        str(tree),
        "--",
        "atowm-action-codex",
        "resume",
        ssh_task.command[-1],
    ]

    # History must not add generated checkout IDs to the target picker.
    shell.open_dialog("take-action", None)
    picker = shell.prompt
    assert isinstance(picker, TakeAction)
    assert source in picker.targets and ssh_task.project not in picker.targets

    # A revised draft abandons the unconfirmed chat. Only the new prompt can run.
    with guest_config.open("a") as file:
        file.write(f'[projects."{repo}"]\ntrust_level = "trusted"\n')
    picker.target.set_active_id(source)
    picker.buffer.set_text("/here Original task")
    pump(lambda: picker.plan, "No remote source folder", timeout=20)
    (guest / "drop-reply").touch()
    picker.submit()
    pump(lambda: picker.error_id and not picker.busy, "Missing disconnect", timeout=25)
    picker.buffer.set_text("/here Revised task")
    picker.submit()
    pump(lambda: len(shell.catalogue.tasks) == 5, "Revised task did not launch", timeout=25)
    revised = shell.catalogue.tasks[0]
    pump(lambda: revised.outcome == "complete", "Revised turn did not finish", timeout=25)
    assert len(runs) == 3 and b"Revised task" in runs[-1] and b"Original task" not in runs[-1]
    messages = [json.loads(line) for line in requests.read_bytes().splitlines()]
    original, edit = [m for m in messages if m["op"] == "prepare"][3:]
    assert original["key"] != edit["key"]
    guest_archive = guest / ".codex/archived_sessions"
    pump(
        lambda: any("Original task" in p.read_text() for p in guest_archive.glob("*.jsonl")),
        "Abandoned remote chat was not archived",
        timeout=20,
    )

    # Opening from SSH defaults to that workspace. A late remote result
    # must not redirect /here or carry remote skill paths into a local run.
    ready = threading.Event()

    def delayed_home() -> tuple[Path, str]:
        ready.wait(5)
        return tree, "Remote checkout"

    with (
        patch.object(shell, "recent", [ssh_task]),
        patch.object(RemotePreparation, "home", side_effect=delayed_home),
    ):
        shell.open_dialog("take-action", None)
    switched = shell.prompt
    assert isinstance(switched, TakeAction)
    assert switched.target.get_active_id() == ssh_task.project
    late = switched.home_request
    assert late
    switched.buffer.set_text("/here Review the changes")
    assert not switched.start.get_sensitive()
    switched.target.set_active_id("local")
    ready.set()
    pump(lambda: late.done() and switched.plan, "Local target did not recover")
    assert switched.plan and switched.plan.folder == home
    assert switched.text() == "/here Review the changes" and not switched.picked
finally:
    finish.set()
    shell.shutdown()
    server.shutdown()
