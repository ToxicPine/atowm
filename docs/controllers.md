# Controllers

Each workspace has one controller. The first terminal or configured app acquires the lock before it starts, including when reopening from history. Commands and agents launched inside that terminal inherit control. Other terminals opened through atowm get separate tokens.

To switch controllers, close the first terminal or run `atowmctl unlock` in it. In the other terminal, run `atowmctl lock`. Repeating `lock` as the owner succeeds. Only the owner can release control, report status, remember or close the workspace, inspect windows or send input.

The broker creates an empty, private lock file beside its socket and removes it when the owning app exits, even after a crash. Bash scripts that want to release control earlier can use an exit trap in the shell that should own it.

```bash
atowmctl lock && trap 'atowmctl unlock' EXIT
```

Both commands are silent on success. Failure returns a nonzero exit status and one JSON line on stderr, for example `{"error":"Another application controls this workspace"}`. The full CLI also accepts `atowm lock` and `atowm unlock`.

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

Use foreground, Wayland-native commands. A GUI that reuses another process or starts through D-Bus can open outside the requested display. Use its independent-instance or separate-profile options. The controller lock follows the foreground process launched by atowm.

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

From a native terminal or a tab with workspace scope, use `atowm close` to close the calling workspace without a confirmation prompt, even if another workspace has focus. Save any work on independent displays first.

## OpenCode example

The [OpenCode plugin](examples/atowm.js) calls `atowmctl` for you. It follows one top-level conversation per OpenCode process. The session title becomes the workspace title, a busy turn starts the timer and permission requests appear in the notification inbox. The completion check means the turn ended without a session error. Check the conversation for the actual test results.

To try it with OpenCode 1.19.3, copy the file to `~/.config/opencode/plugins/atowm.js` and start `opencode` in the terminal holding the controller lock. Use a local process that inherits the workspace environment. Once the session has a title, the plugin saves `kitty opencode --session <id>` for **Super+R**. Change `kitty` in the example if you use another terminal.

## Resume a session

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

**Use trusted applications and agents.** The broker limits its own commands to the granted subtree. All processes still run as the same Unix user with ordinary access to that user's filesystem, session bus and discoverable sockets. A malicious process could bypass the broker. Use a separate OS account or VM for untrusted code. Agents targeting the same display share its seat.

Run these commands from the controller in an ordinary workspace. Choose a window’s numeric `id` from `atowm windows`, including windows in hidden tabs.

```sh
atowm windows
window=42
atowm capture "$window" > window.png
atowm key "$window" Ctrl+l
atowm type "$window" -- 'https://example.org'
atowm key "$window" Return
atowm click "$window" 180 96
```

A click uses logical coordinates from the top left of the application surface. Capture uses `grim -T` and writes PNG to stdout. Check the image scale on HiDPI displays. Hidden apps can throttle rendering or ignore input when inactive.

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

Use a separate Wayland instance. Later windows on the private display stay in the workspace. X11 fallback is disabled. D-Bus activation and existing instances can open windows elsewhere even if placement fails.

**Layout.** `place WINDOW left|right|above|below|tab ANCHOR` regroups windows. `resize WINDOW PERCENT` sets the window’s share of its immediate split (1–99), preserving siblings’ proportions. `swap` exchanges positions. Regrouping and cross-group swaps require an unfocused workspace.

**Retry.** `not_placed` confirms no tiled window took the reservation. With `unknown`, inspect `atowm tree` before retrying. The operation may already have succeeded.

## Previously saved independent displays

Older workspaces and history entries with independent displays retain their original layout tools. To launch the viewer in an empty legacy workspace, choose **⋯ → Start independent display** in the sidebar. Restoring a legacy entry from History starts the viewer directly. The controller lock applies to the whole workspace. A tile-scoped controller can only operate on its own subtree and cannot close the whole workspace.

Inside the agent window, use **Ctrl+Alt+T** for a terminal tab, **Ctrl+Alt+H/V** for a split, **Ctrl+Alt+[ / ]** to switch tabs and **Ctrl+Alt+Q** to close a tab. Drag dividers to resize. **Ctrl+Alt+F** expands a focused tile and **Ctrl+Alt+Escape** restores its parent. These operations can be repeated at any depth. The window toolbar provides a command picker and scope selector.

```sh
atowm tree                            # JSON layout inside the grant
atowm tab -- kitty                    # open in the background, returns app and tile IDs
atowm split horizontal -- kitty
atowm tab --tile "$tile" -- kitty
atowm windows --app "$app"            # Sway tree, including numeric window IDs
atowm wm --app "$app" "$window" focus
atowm display --app "$app"            # WAYLAND_DISPLAY and SWAYSOCK as JSON
```

Use IDs from `tree`, `tab` or `split`. New displays start asynchronously. Wait for the window to appear in `windows` before interacting with it.

Programs on an independent display already inherit its sockets. Run your own Wayland tools there, such as `grim frame.png` or `wtype "hello"`. To target another display within your scope, pass the two variables returned by `atowm display --app ID` to the tool. The broker checks the scope before returning the paths. The tool then talks directly to that compositor. System-wide input devices can affect the user’s seat.

### How it works

The host Sway session reserves space for one GTK layer-shell sidebar and a top bar on each output. Modal overlays take keyboard focus on the active output while open. In independent mode each application tab gets a headless Sway instance, a seat, a software-rendered output and private Wayland and Sway sockets. WayVNC streams that output to GTK over a local Unix socket. There is no TCP listener. Expansion changes the visible subtree and output sizes while application processes keep running. This costs a compositor and viewer per application tab and favours terminals and development tools over GPU-intensive workloads.

| Variable | Meaning |
| --- | --- |
| `ATOWM_TASK`, `ATOWM_CWD` | Task ID and launch directory |
| `ATOWM_TILE`, `ATOWM_APP` | Granted subtree root and caller's display ID |
| `ATOWM_SOCKET`, `ATOWM_TOKEN` | Broker endpoint and bearer token |
| `WAYLAND_DISPLAY`, `SWAYSOCK` | Host display for native apps, private child sockets for agent tabs |

The CLI uses one newline-terminated JSON request per Unix stream connection. For example, send `{"token":"…","op":"tree"}`. Responses contain either `result` or `error`. Keep tokens out of logs and prompts.
