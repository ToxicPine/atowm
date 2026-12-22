# Controllers

Each workspace has one controller. The first terminal or configured app acquires the lock before it starts, including when reopening from history. Commands and agents launched inside that terminal inherit control. Other terminals opened through atowm get separate tokens.

To switch controllers, close the first terminal or run `atowmctl unlock` in it. In the other terminal, run `atowmctl lock`. Repeating `lock` as the owner succeeds. Only the owner can release control, report status, remember or close the workspace, inspect windows or send input.

The broker creates an empty, private lock file beside its socket and removes it when the owning app exits, even after a crash. Bash scripts that want to release control earlier can use an exit trap in the shell that should own it.

```bash
atowmctl lock && trap 'atowmctl unlock' EXIT
```

Both commands are silent on success. Failure returns a nonzero exit status and one JSON line on stderr, for example `{"error":"Another application controls this workspace"}`. The full CLI also accepts `atowm lock` and `atowm unlock`.

For SSH projects, [remote terminals and apps](remote.md#report-progress-from-the-other-computer) can claim the same lock, send reports, [refresh the app list and icons](remote.md#how-the-menu-stays-up-to-date) with `atowmctl refresh-apps` and save a command for that SSH workspace. Window titles work independently of the lock. The reporting channel cannot read History, run local commands or control windows.

## Initial application

Workspaces open in Kitty by default. Set `programs.atowm.controllers` to choose the initial app. **Open with** appears when multiple commands are configured and defaults to the first name alphabetically.

```nix
programs.atowm = {
  enable = true;
  controllers = {
    Agent = [ "kitty" "codex" ];
    Terminal = [ "kitty" ];
  };
};
```

Use foreground, Wayland-native commands. A GUI that reuses another process or starts through D-Bus can open in a different workspace. Use its independent-instance or separate-profile options. The controller lock follows the foreground process launched by atowm.

## Workspace presets

Bind a key to `nop atowm-new NAME` to open the usual workspace creator with
a preset selected. Pick Home, a local checkout or worktree, or an SSH address.
Nothing launches until you submit. **Ctrl+Enter** uses the preset too.
**Super+N** and **Super+Shift+N** keep their defaults.

For example, **Super+Shift+Y** below opens the Coding preset. Install the
applications you reference. This example assumes a local
`atowm-codex.desktop` launcher that can use an SSH backend, Neovim on
the local machine and the remote desktop helper on the SSH host.

```nix
programs.atowm = {
  enable = true;
  workspacePresets.Coding = let
    codex = { localApp = "atowm-codex.desktop"; };
  in {
    local = [
      codex
      { localCommand = [ "kitty" "--" "nvim" ]; rightOf = 1; size = 40; }
      { localApp = "kitty.desktop"; below = 2; size = 35; }
    ];
    remote = [
      codex
      { remoteApp = "org.gnome.TextEditor.desktop"; rightOf = 1; size = 40; }
      { remoteCommand = [ "htop" ]; below = 2; size = 35; }
    ];
  };
  extraSwayConfig = ''
    bindsym --no-repeat Mod4+Shift+y nop atowm-new Coding
  '';
};
```

For a terminal-only preset, use `local = [ { localCommand = [ "kitty" ]; } ];`.
Omitting a list or leaving it empty uses normal creation for that location,
including the launcher for SSH projects.

Each window has one launch target.

| Setting | What opens |
| --- | --- |
| `localApp` | A local desktop entry by ID, including ordinary apps omitted from the SSH launcher. |
| `localCommand` | A local executable or script with an argument list. No shell expansion. |
| `remoteApp` | A desktop entry on the SSH host, streamed in a [VNC viewer](remote.md#optional-linux-support-for-remote-apps). |
| `remoteCommand` | A program with arguments in a local Kitty window running [SSH](remote.md#open-a-terminal-over-ssh) in the remote project directory. |

Local processes start in the selected checkout or worktree. In SSH workspaces
they start in your local home directory and receive `ATOWM_SSH_DESTINATION`,
`ATOWM_SSH_PORT` and `ATOWM_REMOTE_PATH`. An empty port uses your SSH
configuration. An empty path means the remote home directory. Remote targets
are valid only in the `remote` list.

The first window owns the controller lock. Number windows from 1. Give each
later window one of `rightOf`, `below` or `tabWith` pointing to an earlier
number. For example, `{ localCommand = [ "kitty" ]; tabWith = 1; }` adds
a tab to the controller's pane. On a split, `size` sets the new pane's
percentage (1–99) of its immediate split.

Use foreground applications that open their own tiled Wayland windows.
A wrapper script should use `exec` to start the window. ATOWM waits for each
window before placing the next. If a window fails to open, its dependents
are skipped and independent windows can still open. Closing the workspace
or releasing control stops the remaining launches. Switching workspaces,
reconnecting and resuming from History do not replay a preset.

## Report task status

Use [atowmctl](../tools/README.md) in shell hooks or import `atowm_tools` from Python. Both use the workspace inherited from the launching app. The desktop package includes `atowmctl`. To build just the client, run `nix build .#tools` from the repository root.

```sh
atowmctl title -- "Review index rebuild"
atowmctl working
if make test; then
  atowmctl complete
else
  atowmctl failed
  atowmctl attention -- "Tests failed"
fi
```

The `--` separator ends option parsing. Use it before free-form text in `title`, `attention` and `type` so a leading dash is treated literally. Quote shell variables as well, as in `atowmctl title -- "$title"`.

Use `atowmctl ack` to clear an attention request. If the reporting controller exits while working, atowm marks the run stopped. The full `atowm` CLI accepts the same reports and prints the resulting sidebar section.

The controller can use `atowm close` to close its workspace without a confirmation prompt, even while another workspace has focus. The last workspace stays open.

## Read workspace status

`atowm status` prints one JSON line for the controller’s workspace without acknowledging attention. Only `working` includes `started_at` (Unix seconds). The optional `attention` message can also appear with `idle`, `complete`, `stopped` or `failed`.

```json
{"title":"Review index rebuild","pinned":false,"snoozed":false,"state":{"kind":"working","started_at":1700000000},"attention":"Approve changes?"}
```

## OpenCode example

The [OpenCode plugin](examples/atowm.js) calls `atowmctl` for you. It follows one top-level conversation per OpenCode process. The session title becomes the workspace title, a busy turn starts the timer and permission requests appear in the notification inbox. The completion check means the turn ended without a session error. Check the conversation for the actual test results.

To try it with OpenCode 1.19.3, copy the file to `~/.config/opencode/plugins/atowm.js` and start `opencode` in the terminal holding the controller lock. Use a local process that inherits the workspace environment. Once the session has a title, the plugin saves `kitty opencode --session <id>` for **Super+R**. Change `kitty` in the example if you use another terminal.

## Resume a session

For an [SSH workspace](remote.md#resume-from-history), run `atowmctl remember -- vim forecast.py` on the host. Supply the remote program directly. History starts Kitty and SSH for you.

Open workspaces persist across logins. To save a separate entry in **Super+R** history, run `atowm remember` from the controller or its hook. This works the same way for Home, projects and worktrees. The directory defaults to the caller’s current directory. Calling `remember` again replaces the entry for that workspace. Closing the workspace leaves history unchanged.

This Bash exit hook saves a command to reopen the current checkout in Vim. It ignores further hangups during the save and disconnects from the closing terminal.

```bash
trap '
  trap "" HUP
  trap - EXIT
  exec atowm remember --title "Review sidebar" -- kitty vim atowm/src/atowm/workspaces/rail.py </dev/null >/dev/null 2>&1
' HUP EXIT
```

For a session-aware controller, pass its resume arguments after `--`, including the terminal wrapper if needed. This example assumes the agent provides a session ID and a `resume` command.

```bash
atowm remember --cwd "$PWD" --title "Review sidebar" -- kitty my-agent resume "$SESSION_ID"
```

For `remember`, `tab` and `split`, put `--` immediately before the executable. atowm passes the following arguments directly to the program, including any further `--` separators.

The controller is responsible for restoring its conversation or application state. Other windows and split layouts are not replayed. Commands are stored in plain text in the user-only catalogue, so keep credentials out of arguments. When the controller exits, its exit hook has five seconds for one final history write. Claiming the lock in another terminal ends that grace period immediately. Save history before an explicit unlock. Programs that exit abruptly may miss their hook. Run `atowm remember` as soon as a session ID is available if losing it would be costly.

## Background control

**Use trusted applications and agents.** The broker limits its own commands to the controller’s workspace. All processes still run as the same Unix user with ordinary access to that user's filesystem, session bus and discoverable sockets. A malicious process could bypass the broker. Use a separate OS account or VM for untrusted code.

Run these commands from the controller in your workspace. Choose a window’s numeric `id` from `atowm windows`, including windows in hidden tabs.

```sh
atowm windows
window=42
atowm capture "$window" > window.png
atowm key "$window" Ctrl+l
atowm type "$window" -- 'https://example.org'
atowm key "$window" Return
atowm click "$window" 180 96
atowm click "$window" 180 96 --button right
atowm click "$window" 180 96 --double
atowm scroll "$window" 180 96 down 3
atowm drag "$window" 20 50 240 50
```

Pointer coordinates are logical pixels from the top left of the application surface. Clicks and drags accept `--button left|middle|right` and default to left. A double-click sends two press and release pairs. Scroll accepts `up`, `down`, `left` or `right` and an optional count of 1–100 wheel steps (default 1).

A drag presses at the first point, moves in a straight line and releases at the second point in one request. Before pressing, Sway checks that the start and up to 32 sampled motion points hit the same input surface. All events share one timestamp. This works for text selection and sliders. Apps that use drag speed may ignore the gesture. You can’t hold a button across requests, drag between surfaces or start a compositor-managed drag and drop.

Right-click works for actions handled inside the window. Separate popup surfaces can’t be targeted, and Sway dismisses popup grabs requested with background input serials. Use the foreground for context menus.

Capture uses `grim -T` and writes PNG to stdout. Check the image scale on HiDPI displays. Hidden apps can throttle rendering or ignore input when inactive.

Each input command targets one client. The atowm build of Sway rejects input while locked or when any window on that Wayland connection has keyboard or pointer focus. It never switches focus or moves the cursor. Use separate app instances when sharing a process would put the user and the agent on the same connection.

Use up to 256 printable characters or XKB key names per call. The active keyboard layout must support the full sequence. Combine keys with `Ctrl+`, `Alt+` or `Shift+`. Avoid secrets in command arguments and compositor logs.

In the background, `atowm wm "$window" ACTION` accepts `kill`, `split h`, `split v`, `layout tabbed` and `layout toggle split`. Quote multiword actions. Focus, directional moves, floating and fullscreen still require a focused workspace.

### Native window control

With atowm’s Sway build, a controller can work in a hidden workspace or on another monitor without taking focus. Use tiled Wayland IDs from `atowm windows`. Sway checks the workspace and targets before editing, and refuses locked sessions, active drags and fullscreen layouts.

```sh
atowm tab --anchor 42 -- kitty
atowm split --anchor 42 vertical -- kitty
atowm place 57 below 42
atowm resize 57 30
atowm swap 42 57
```

**Launch.** A tab joins the anchor’s strip. A split opens right (`horizontal`) or below (`vertical`). The reply identifies the mapped window and its Wayland client, e.g. `{"window":57,"pid":1234}`. Without an anchor, launches require focus and return a PID.

One launch can reserve an anchor for up to 12 seconds. Before the split direction or command, add `--fork` to allow early launcher exit or `--wait-for-tiled` to allow startup dialogs. Only a tiled window completes placement. Cancellation disconnects pending clients.

Use a separate Wayland instance. Later windows opened through the same private Wayland socket stay in the workspace. X11 fallback is disabled. D-Bus activation and existing instances can open windows elsewhere even if placement fails.

**Layout.** `place WINDOW left|right|above|below|tab ANCHOR` regroups windows. `resize WINDOW PERCENT` sets the window’s share of its immediate split (1–99), preserving siblings’ proportions. `swap` exchanges positions. Regrouping and cross-group swaps require an unfocused workspace.

**Retry.** `not_placed` confirms no tiled window took the reservation. With `unknown`, inspect `atowm tree` before retrying. The operation may already have succeeded.

## Controller protocol

After upgrading, restart the session and use the matching CLI. The broker rejects obsolete display, tile and app arguments.

| Variable | Meaning |
| --- | --- |
| `ATOWM_TASK`, `ATOWM_CWD` | Task ID and launch directory |
| `ATOWM_SOCKET`, `ATOWM_TOKEN` | Broker endpoint and bearer token |

The CLI uses one newline-terminated JSON request per Unix stream connection. For example, send `{"token":"…","op":"tree"}`. Responses contain either `result` or `error`. Keep tokens out of logs and prompts.
