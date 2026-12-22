# Controllers

Workspaces start unlocked, including those reopened from History. Run `atowmctl lock` in any workspace terminal to claim control. Programs started there share its token. Other terminals get their own tokens.

With an exclusive lock, only the owner can report status, save history, close the workspace or control windows. Repeating `lock` as the owner succeeds. To hand off control, close the owning terminal or run `atowmctl unlock` there, then claim the lock elsewhere.

The broker creates an empty, private lock file beside its socket and removes it when the owning app exits, even after a crash. Bash scripts that want to release control earlier can use an exit trap in the shell that should own it.

```bash
atowmctl lock && trap 'atowmctl unlock' EXIT
```

Both commands are silent on success. Failure returns a nonzero exit status and one JSON line on stderr, for example `{"error":"Another application controls this workspace"}`. The full CLI also accepts `atowm lock` and `atowm unlock`.

For SSH projects, [remote terminals and apps](remote.md#report-progress-from-the-other-computer) can claim the same lock, send reports, [refresh the app list and icons](remote.md#how-the-menu-stays-up-to-date) with `atowmctl refresh-apps` and save a command for that SSH workspace. Window titles work independently of the lock. The reporting channel cannot read History, run local commands or control windows.

## Share progress across windows

[Codex](../codex/README.md) and the [OpenCode example](#opencode-example) can run side by side. Start each in its own atowm terminal. The first participant owns the title, History entry and window commands. When its terminal closes or unlocks, the next participant takes over. Processes in the same terminal share one token and count as one participant.

A request for input takes priority in the sidebar. If several windows need input, atowm shows the first in join order. Answering that request reveals the next one. Opening the workspace or dismissing attention acknowledges all current messages. The timer continues while any window is working. Once work ends, a failure takes precedence over a stopped turn, then a successful completion. Idle windows have no result to contribute.

To integrate another tool, use `atowmctl share STATE [ATTENTION]` instead of `lock`. It prints `owner` or `member`. Each call replaces just this terminal’s state and clears its previous message unless you supply one. You can safely send the current state again after reconnecting.

```sh
atowmctl share working
atowmctl share working -- "Approve the forecast tests?"
atowmctl share complete
```

A different terminal’s exclusive lock blocks sharing. Only its owner can opt in by calling `share`. After joining, each participant can also use the ordinary run, attention and acknowledgement commands for its own reports. Use `atowmctl unlock` to leave. The lock file lasts until the last participant leaves.

## Workspace presets

New workspaces start empty. Set `programs.atowm.defaultWorkspacePreset.local` for Home and local projects, and `.remote` for SSH projects. Each selects a named preset independently. Leave either unset to start those workspaces empty.

Bind `nop atowm-new NAME` to preselect a different preset. Press **Shift+Enter** in the project picker to skip the preset once. For local projects, you can also choose **None** under **Preset** while reviewing the checkout.

```nix
programs.atowm = {
  enable = true;
  defaultWorkspacePreset.local = "Terminal";
  defaultWorkspacePreset.remote = "Coding";
  workspacePresets.Terminal.local = [ { localCommand = [ "kitty" ]; } ];
  workspacePresets.Coding = {
    local = [
      { localCommand = [ "kitty" "nvim" ]; }
      { localCommand = [ "kitty" ]; rightOf = 1; size = 40; }
      { localCommand = [ "kitty" "lazygit" ]; tabWith = 2; }
    ];
    remote = [
      { remoteCommand = [ "nvim" ]; }
      { remoteApp = "org.gnome.TextEditor.desktop"; rightOf = 1; size = 40; }
      { localApp = "kitty.desktop"; below = 2; }
    ];
  };
  extraSwayConfig = ''
    bindsym --no-repeat Mod4+Shift+y nop atowm-new Coding
  '';
};
```

This replaces `programs.atowm.controllers`. Move each command to a one-window preset like `Terminal` above.

Each window sets exactly one target.

| Setting | What opens |
| --- | --- |
| `localApp` | A local desktop entry by ID. |
| `localCommand` | A local executable and its arguments, without shell expansion. |
| `remoteApp` | A desktop entry on the SSH host, [streamed over VNC](remote.md#optional-linux-support-for-remote-apps). |
| `remoteCommand` | A program in a Kitty window running [SSH](remote.md#open-a-terminal-over-ssh) in the remote project directory. |

Remote targets belong only in `remote`. Local windows there start in your home directory with the [SSH variables](remote.md#add-a-local-wrapper), so a wrapper can connect to the same host.

Windows are numbered from 1 and open in order. Each later window sets one of `rightOf`, `below` or `tabWith` to an earlier number. `size` is the new pane's percentage of its split.

Use foreground applications that open their own tiled Wayland window. If one fails to open, the windows that reference it are skipped. Closing the workspace stops the remaining launches. A preset runs only at creation, never when switching, reconnecting or resuming from History.

## Report task status

Use [atowmctl](../tools/README.md) in shell hooks or import `atowm_tools` from Python. Both use the workspace inherited from the launching app. The desktop package includes `atowmctl`. To build just the client, run `nix build .#tools` from the repository root.

```sh
atowmctl lock || exit 1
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

The [OpenCode plugin](examples/atowm.js) calls `atowmctl` for you. It follows one top-level conversation per OpenCode process. A busy turn starts the timer and permission requests appear in the notification inbox. The completion check means the turn ended without a session error. Check the conversation for the actual test results.

To try it with OpenCode 1.19.3, copy the file to `~/.config/opencode/plugins/atowm.js` on the machine running OpenCode and start `opencode` in a workspace terminal. Replace older copies when upgrading. If another terminal holds an exclusive lock, OpenCode still runs.

When it owns the workspace, the plugin sets the title and saves `kitty opencode --session <id>` for **Super+R**. Change `kitty` if you use another terminal. Over [SSH](remote.md#report-progress-from-the-other-computer), install the matching `atowmctl` on the host. The plugin saves a remote OpenCode command and retries its latest status if the SSH connection drops.

## Resume a session

Run `atowm remember` from the controller or its hook to save a launch for **Super+R**. The directory defaults to the caller’s current directory. Each save replaces the workspace’s previous entry. Closing the workspace leaves history unchanged.

In [SSH workspaces](remote.md#resume-from-history), desktop commands run locally with the workspace’s SSH variables. Use `atowm remember -- on-remote -- vim forecast.py` to reopen Vim on the host.

This Bash exit hook saves a command to reopen the current checkout in Vim. It ignores further hangups during the save and disconnects from the closing terminal.

```bash
atowmctl lock && trap '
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
