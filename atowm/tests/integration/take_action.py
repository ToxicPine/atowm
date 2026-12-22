"""Real Sway, Kitty, private Codex app-server and TUI with a local Responses fixture."""

import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from atowm.autocomplete import Autocomplete
from atowm.codex.client import Server
from atowm.environment import Environment
from atowm.session import sway
from atowm.session.shell import Shell
from atowm.settings import Settings
from atowm.theme import load_theme
from atowm.workspaces.action_server import ActionOptions, stage
from atowm.workspaces.action_terminal import START
from atowm.workspaces.composer import TakeAction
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
(preview / "config.toml").write_text(
    f'notify = ["touch", "{home}/preview-notified"]\n' + (codex / "config.toml").read_text()
)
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
    keys("-M", "logo", "-M", "shift", "-k", "a", "-m", "shift", "-m", "logo")
    assert isinstance(shell.prompt, TakeAction)
    dialog = shell.prompt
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
    pump(lambda: dialog.start.get_label() == "Confirm", "Unseen destination", timeout=20)
    assert json.loads(previews[-1])["reasoning"]["effort"] == "medium"
    assert dialog.path.get_text() == "~/src/example"
    assert "New worktree from main" in dialog.status.get_text()
    assert not runs and not (home / ".atowm/worktrees").exists()
    assert not (home / "preview-notified").exists()
    keys(" repo")
    pump(lambda: dialog.suffix, "Missing completion", timeout=20)
    assert dialog.path.get_text() == "~/src/example"
    assert dialog.status.get_text() == "New worktree from main"
    keys(" $repo-")
    pump(lambda: dialog.matches, "Missing destination skill", timeout=20)
    keys("-k", "Return")
    assert dialog.text().endswith("$repo-check ")
    # Fail the catalogue write after staging. Retrying must leave one active
    # chat and start exactly one turn in the original worktree.
    with (
        patch("atowm.workspaces.action.uid", return_value="abcdef123456"),
        patch.object(shell.catalogue, "file", home),
    ):
        keys("-k", "Return")
        pump(
            lambda: any(prompt in p.read_text() for p in archived.glob("*.jsonl")),
            "Chat was not archived",
            timeout=20,
        )
    assert not runs and shell.catalogue.tasks == [home_task]
    assert dialog.start.get_label() == "Retry"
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
finally:
    finish.set()
    shell.shutdown()
    server.shutdown()
