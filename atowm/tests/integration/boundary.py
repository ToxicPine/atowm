"""Move windows between workspaces and check who can control them afterwards."""

import json
import os
import signal
import subprocess
from collections.abc import Callable
from pathlib import Path

from atowm.environment import Environment
from atowm.keybindings import Keybindings
from atowm.model import Task
from atowm.session import sway
from atowm.session.origins import Origin
from atowm.session.shell import Shell
from atowm.settings import Settings
from atowm.theme import load_theme
from atowm.workspaces.history import travellers
from desktop import input_devices, pump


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


def exercise_controller(shell: Shell, drag: Callable[[int, int], None]) -> None:
    home = shell.current
    task, owner = controlled(shell)
    log = Path(task.cwd) / "visitor-log"
    visitor = launch(shell, task, owner, "placement-probe", str(log))
    move(visitor, home)
    assert visitor in windows(home)
    feed = shell.notifications.feed

    def stays(message: str, *commands: str | Callable[[], None], reject: bool = False) -> None:
        where = windows(task)[owner]["rect"]
        for command in commands:
            try:
                if isinstance(command, str):
                    sway.command(command)
                else:
                    command()
            except ValueError as error:
                assert reject and "controls its workspace" in str(error), (message, error)
            else:
                assert not reject, message
        node = windows(task).get(owner)
        assert node is not None, message
        assert node["rect"] == where, (message, node["rect"], where)

    here = f"[con_id={owner}]"
    away = f"move container to workspace {sway.workspace(home)}"
    stays("Controller moved to another workspace", f"{here} {away}", reject=True)
    pump(lambda: shell.held_notice in feed.history, "No reason given for the refused move")
    unused = "move container to workspace unused"
    stays("Controller moved to a new workspace", f"{here} {unused}", reject=True)
    assert not any(w["name"] == "unused" for w in sway.query("get_workspaces"))
    stays("Controller swapped away", f"{here} swap container with con_id {visitor}", reject=True)
    stays("Controller swapped out", f"[con_id={visitor}] swap container with con_id {owner}", reject=True)
    stays("Controller hid in the scratchpad", f"{here} move scratchpad", reject=True)
    sibling = launch(shell, task, owner, "placement-probe", str(log))
    sway.command(f"{here} split v")
    group = next(n for n in sway.nodes(sway.subtree(task)) if owner in [c["id"] for c in n["nodes"]])
    assert group["type"] == "con"
    stays("Controller moved with its group", f"[con_id={group['id']}] {away}", reject=True)
    # Focusing the workspace moves its tiles together. A refusal must not regroup them.
    shell.open(task)

    def shape(node: sway.Node) -> tuple[str, list[object]]:
        return node["layout"], [shape(n) for n in node["nodes"]]

    before = shape(sway.subtree(task))
    sway.command(f"{here} focus")
    sway.command("focus parent; focus parent")
    assert sway.focus_path(sway.query("get_tree"))[-1]["type"] == "workspace"
    for route in (away, "move container to scratchpad"):
        stays("Controller moved with its workspace", route, reject=True)
        assert shape(sway.subtree(task)) == before, route
    shell.open(home)
    move(sibling, home)

    # Neither trade places with a scratchpad window nor join a hidden group.
    spare = launch(shell, task, owner, "placement-probe", str(log))
    sway.command(f"[con_id={spare}] move scratchpad, scratchpad show")
    move(spare, task)
    stays("Controller joined the scratchpad", f"{here} swap container with con_id {spare}", reject=True)
    sway.command(f"[con_id={visitor}] split v")
    group = next(n for n in sway.nodes(sway.subtree(home)) if [c["id"] for c in n["nodes"]] == [visitor])
    sway.command(f"[con_id={group['id']}] move scratchpad; [con_id={visitor}] mark hidden")
    stays("Controller joined a hidden group", f"{here} move container to mark hidden", reject=True)

    # The shell restores a hold that Sway lost, and lets other locks go.
    sway.command("atowm_controllers")
    shell.event({"first": True})
    stays("Hold was not restored", f"{here} {away}", reject=True)

    # Cross monitors with the keyboard, a title drag and a floating window.
    first = sway.query("get_workspaces")[0]["output"]
    sway.command("create_output")
    display = shell.window.get_display()
    pump(lambda: display.get_n_monitors() == 2, "No second monitor")
    second = next(o for o in sway.query("get_outputs") if o["name"] != first)
    sway.command(f"output {first} position 0 0; output {second['name']} position 1440 0")
    pump(lambda: windows(task)[owner]["rect"]["x"] < 1440, "Outputs did not settle")
    shell.open(task)
    sway.command(f"{here} focus")
    stays("Controller moved to the next monitor", *["move right"] * 4)
    # Another window can cross, and its tag has to follow without an event.
    sway.command(f"[con_id={spare}] move absolute position 1900 300")
    crossed = next(w for w in sway.windows(sway.query("get_tree")) if w["id"] == spare)
    assert spare not in windows(task) and "atowm_origin" in crossed, "No tag on the next monitor"
    title, body = windows(task)[owner]["deco_rect"], windows(task)[owner]["rect"]
    x, y = body["x"] + 40, body["y"] - title["height"] // 2
    stays(
        "Controller dragged to the next monitor",
        f"seat seat0 cursor set {x} {y}",
        lambda: drag(1500, 400),
    )
    sway.command(f"{here} floating enable, sticky enable")
    stays("Floating controller crossed monitors", f"{here} move absolute position 1900 300")
    # A sticky window normally follows its monitor to the next workspace.
    shell.open(home)
    pump(lambda: shell.current is home, "Workspace did not change")
    assert owner in windows(task) and owner not in windows(home)

    # Only the lock holds it. Afterwards it can leave, and return to be held.
    sway.command(f"{here} sticky disable, floating disable")
    token = shell.control.owners[task.id]
    shell.control.unlock(task)
    move(owner, home)
    assert owner in windows(home)
    shell.control.lock(task, token)
    move(owner, task)
    stays("Returning controller was not held", f"{here} {away}", reject=True)
    print("The controller's window stays until it releases its workspace")


def exercise_origin(shell: Shell) -> None:
    home = shell.current
    task, owner = controlled(shell)
    # An app chooses its own environment, and part of it reaches a Sway command.
    env = {**os.environ, "ATOWM_TASK": f"{task.id} x; exit", "ATOWM_CWD": "/"}
    with subprocess.Popen(["sleep", "60"], env=env) as app:
        assert Origin.of_process(app.pid) is None
        app.kill()
    shell.change(task, "title", "Desktop guide")
    visitor = launch(shell, task, owner, "placement-probe", str(Path(task.cwd) / "origin-log"))
    before = windows(task)[visitor]
    assert "atowm_origin" not in before
    move(visitor, home)

    def reads(label: str, *, opened: bool = True, named: bool = True) -> bool:
        tag = windows(home)[visitor].get("atowm_origin")
        return bool(tag) and (tag["label"], tag["open"], tag["named"]) == (label, opened, named)

    shell.open(home)
    pump(lambda: reads("Desktop guide"), "Moved window did not name its workspace")
    focus = sway.focus_path(sway.query("get_tree"))[-1]["id"]
    shell.change(task, "title", "Review")
    pump(lambda: reads("Review"), "Origin kept the old name")
    title = home.title
    shell.change(home, "title", "Review")
    pump(lambda: reads("~ / Review"), "Two workspaces share one origin name")
    shell.change(home, "title", title)
    pump(lambda: reads("Review"), "Origin kept its project after the clash ended")
    # The tag is only a description. Nothing else about the window changes.
    after = windows(home)[visitor]
    assert after["name"] == before["name"] and after["pid"] == before["pid"]
    assert after["deco_rect"]["height"] == before["deco_rect"]["height"]
    assert sway.focus_path(sway.query("get_tree"))[-1]["id"] == focus
    assert json.loads(atowm(shell, task, "status"))["title"] == "Review"
    assert atowm(shell, task, "capture", str(owner)).startswith(b"\x89PNG")
    assert b"outside" in atowm(shell, task, "capture", str(visitor), reject=True)

    # Sway refits it on every resize, without another word from the shell.
    # The probe draws its own title when floating, unless told otherwise.
    sway.command(f"[con_id={visitor}] floating enable, border normal")

    def fits(width: int) -> bool:
        node = windows(home)[visitor]
        tag, frame = node["atowm_origin"], node["rect"]
        end = tag["rect"]["x"] + tag["rect"]["width"]
        # Inside the frame's one-pixel border.
        inside = frame["x"] < tag["rect"]["x"] and end == frame["x"] + width - 1
        return frame["width"] == width and tag["visible"] and inside

    for width, named in ((400, True), (110, False), (400, True)):
        sway.command(f"[con_id={visitor}] resize set width {width} px height 300 px")
        pump(lambda: fits(width) and reads("Review", named=named), f"Wrong tag at {width}px")

    shell.action("workspaces")
    assert shell.guide
    number = shell.keys.badge(shell.workspaces().index(task) + 1)
    origins = [o for surface in shell.guide.surfaces.values() for o in surface.origins]
    # Once on the title and once below the icon.
    assert [(o.task, o.number.get_text()) for o in origins] == [(task, number)] * 2
    shell.guide.browse(shell.workspaces().index(task))
    assert all(o.get_style_context().has_class("cursor") for o in origins)
    shell.guide.close()

    name = after["name"]
    assert travellers(shell, task) == [f"{name} stays open in {home.title}."]
    assert travellers(shell, home) == [f"This includes {name} from Review."]
    sway.command(f"[con_id={visitor}] floating disable")
    move(visitor, task)
    pump(
        lambda: "atowm_origin" not in windows(task)[visitor], "Tag stayed on after the window went home"
    )
    # Sway sends no event for the moves below, so it has to know by itself.
    local = shell.spawn(home, ["placement-probe", str(Path(home.cwd) / "local-log")])
    pump(lambda: windows(home), "Local window did not open")
    (resident,) = windows(home)
    assert windows(home)[resident]["pid"] == local
    sway.command(f"[con_id={visitor}] swap container with con_id {resident}")
    pump(lambda: reads("Review"), "Swapped window did not name its workspace")
    move(resident, home)
    sway.command(f"[con_id={visitor}] split v")
    group = next(n for n in sway.nodes(sway.subtree(home)) if [c["id"] for c in n["nodes"]] == [visitor])
    for place in (task, home):
        move(group["id"], place)
        pump(lambda: visitor in windows(place), "Tab group did not move")
        tagged = "atowm_origin" in windows(place)[visitor]
        assert tagged == (place is home), "Tag did not follow a tab group"
    # Only one workspace shows a sticky window at a time.
    move(visitor, task)
    shell.open(task)
    sway.command(f"[con_id={visitor}] floating enable, sticky enable, border normal")
    shell.open(home)
    pump(lambda: visitor in windows(home), "Sticky window stayed behind")
    pump(lambda: reads("Review", named=False), "Sticky window did not name its workspace")
    sway.command(f"[con_id={visitor}] sticky disable, floating disable")

    shell.close_workspace(task)
    pump(lambda: task not in shell.catalogue.tasks, "Workspace did not close")
    pump(lambda: reads("~", opened=False), "Origin still points to a closed workspace")
    for pid in {w["pid"] for w in windows(home).values()}:
        os.kill(pid, signal.SIGTERM)
    pump(lambda: not windows(home), "Windows left behind")
    pump(lambda: not shell.origins.folders, "Still watching a closed window's folder")
    print("Windows name the workspace they came from")


load_theme()
environment = Environment.read()
sway.use(environment.compositor)
shell = Shell(environment.runtime, environment, Settings(keys=Keybindings(json.loads(os.environ["TEST_KEYS"]))))
try:
    with input_devices() as drag:
        exercise_moved_application(shell)
        exercise_origin(shell)
        exercise_controller(shell, drag)
finally:
    shell.shutdown()
