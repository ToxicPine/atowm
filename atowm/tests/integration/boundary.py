"""Move windows between workspaces and check who can control them afterwards."""

import json
import os
import signal
import subprocess
from pathlib import Path

from atowm.environment import Environment
from atowm.keybindings import Keybindings
from atowm.model import Task
from atowm.session import sway
from atowm.session.shell import Shell
from atowm.settings import Settings
from atowm.theme import load_theme
from desktop import pump


def windows(task: Task) -> dict[int, sway.Node]:
    return {w["id"]: w for w in sway.windows(sway.subtree(task))}


def appeared(task: Task, before: set[int], message: str) -> int:
    pump(lambda: windows(task).keys() - before, message)
    (ident,) = windows(task).keys() - before
    return ident


def move(ident: int, task: Task) -> None:
    sway.command(f"[con_id={ident}] move container to workspace {sway.workspace(task)}")


def atowm(shell: Shell, task: Task, *args: str, reject: bool = False) -> bytes:
    env = {**os.environ, "ATOWM_SOCKET": shell.control.path, "ATOWM_TOKEN": shell.control.owners[task.id]}
    request = shell.pool.submit(
        lambda: subprocess.run(["atowm", *args], env=env, capture_output=True, timeout=20)
    )
    pump(request.done, "Request hung", timeout=20)
    result = request.result()
    assert bool(result.returncode) == reject, (args, result.stderr)
    return result.stderr if reject else result.stdout


def controlled(shell: Shell) -> tuple[Task, int]:
    """Open a workspace whose only window owns its lock."""
    task = shell.catalogue.add_home()
    shell.open(task)
    shell.spawn(task, ["kitty", "bash", "--norc", "-c", "atowmctl lock; exec bash --norc"])
    pump(lambda: task.id in shell.control.owners, "Terminal could not claim control")
    (owner,) = windows(task)
    return task, owner


def launch(shell: Shell, task: Task, anchor: int, *command: str) -> int:
    reply = atowm(shell, task, "tab", "--anchor", str(anchor), "--", *command)
    return int(json.loads(reply)["window"])


def exercise_moved_application(shell: Shell) -> None:
    home = shell.current
    task, owner = controlled(shell)
    folder = Path(task.cwd)
    editor = launch(shell, task, owner, "placement-probe", str(folder / "editor-log"), "save")
    wait = f"until test -e {folder}/go; do sleep .02; done; exec placement-probe {folder}/child-log"
    terminal = launch(shell, task, owner, "kitty", "bash", "--norc", "-c", f"({wait}) & exec bash --norc")
    for ident in (editor, terminal):
        move(ident, home)
    assert windows(task).keys() == {owner} and {editor, terminal} <= windows(home).keys()
    # Access follows the window straight away.
    assert b"outside" in atowm(shell, task, "capture", str(editor), reject=True)

    # So do its later windows, with and without a parent.
    before = {*windows(home)}
    (folder / "go").touch()
    child = appeared(home, before, "A moved terminal's child opened in the old workspace")
    sway.command(f"[con_id={editor}] kill")
    dialog = appeared(home, {*before, child}, "A moved editor's save dialog opened in the old workspace")
    assert windows(home)[dialog]["name"] == "Save changes?"
    assert windows(task).keys() == {owner}

    # Closing the workspace the editor came from must not cost it the dialog.
    shell.close_workspace(task)
    pump(lambda: task not in shell.catalogue.tasks, "Workspace did not close")
    before = {*windows(home)}
    assert {editor, terminal, child, dialog} <= before
    sway.command(f"[con_id={editor}] kill")
    second = appeared(home, before, "The save dialog was refused after its first workspace closed")
    assert windows(home)[second]["name"] == "Save changes?"
    for pid in {w["pid"] for w in windows(home).values()}:
        os.kill(pid, signal.SIGTERM)
    pump(lambda: not windows(home), "Windows left behind")
    print("Moved applications keep their dialogs, children and boundary")


load_theme()
environment = Environment.read()
sway.use(environment.compositor)
shell = Shell(environment.runtime, environment, Settings(keys=Keybindings(json.loads(os.environ["TEST_KEYS"]))))
try:
    exercise_moved_application(shell)
finally:
    shell.shutdown()
