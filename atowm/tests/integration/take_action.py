"""Real Sway, Kitty, private Codex app-server and TUI with a local Responses fixture."""

import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from atowm.autocomplete import Autocomplete
from atowm.environment import Environment
from atowm.session import sway
from atowm.session.shell import Shell
from atowm.settings import Settings
from atowm.theme import load_theme
from atowm.workspaces.composer import TakeAction
from desktop import keys, pump

home = Path.home()
project = home / "src" / "example"
project.mkdir(parents=True)
subprocess.run(["git", "init", "-q", "-b", "main", str(project)], check=True)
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
        "--allow-empty",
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
codex = home / ".codex"
skill = codex / "skills" / "check-build"
skill.mkdir(parents=True)
(skill / "SKILL.md").write_text(
    "---\nname: check-build\ndescription: Check build results\n---\nInspect the build log for failures.\n"
)
(codex / "config.toml").write_text(f"""
model_provider = "fixture"
model = "gpt-6.2-sol"
check_for_update_on_startup = false
[model_providers.fixture]
name = "fixture"
base_url = "http://127.0.0.1:{server.server_port}/v1"
wire_api = "responses"
[projects."{home}/.atowm/worktrees/abcdef123456"]
trust_level = "trusted"
""")
load_theme()
env = Environment.read()
sway.use(env.compositor)
options = Autocomplete(model="gpt-6.2-astra", reasoningEffort="medium", debounceMs=300)
shell = Shell(env.runtime, env, Settings(autocomplete=options))
try:
    home_task = shell.current
    shell.catalogue.projects.append(str(project))
    keys("-M", "logo", "-M", "shift", "-k", "a", "-m", "shift", "-m", "logo")
    assert isinstance(shell.prompt, TakeAction)
    dialog = shell.prompt
    keys("-k", "slash", "-k", "Tab")
    assert dialog.text() == "/worktree ", dialog.text()
    keys("$check-b")
    pump(lambda: dialog.matches, "Missing skill", timeout=20)
    keys("-k", "Tab")
    assert dialog.text() == "/worktree $check-build "
    # Submit before the debounce expires. A change of destination must be
    # visible before we can create a checkout or send the request.
    keys(prompt, "-k", "Return")
    pump(lambda: dialog.start.get_label() == "Confirm", "Unseen destination", timeout=20)
    assert json.loads(previews[-1])["reasoning"]["effort"] == "medium"
    assert dialog.path.get_text() == "~/src/example"
    assert "New worktree from main" in dialog.status.get_text()
    assert not runs and not (home / ".atowm/worktrees").exists()
    keys(" repo")
    pump(lambda: dialog.suffix, "Missing completion", timeout=20)
    assert dialog.path.get_text() == "~/src/example"
    assert dialog.status.get_text() == "New worktree from main"
    with patch("atowm.workspaces.action.uid", return_value="abcdef123456"):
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
    assert suggestion.encode() not in runs[0]
    assert json.loads(runs[0])["model"] == "gpt-6.2-sol"
    assert b"Inspect the build log for failures" in runs[0]
    assert task.command[2:4] == ["codex", "resume"]
    assert not (codex / "app-server-daemon").exists()
finally:
    finish.set()
    shell.shutdown()
    server.shutdown()
