# Controllers

Foot is the default controller. To offer an agent as well, install it on the session PATH and give each command a name. The workspace dialog selects the first name alphabetically.

```nix
programs.atowm = {
  enable = true;
  controllers = {
    Agent = [ "foot" "codex" ];
    Terminal = [ "foot" ];
  };
};
```

Use foreground, Wayland-native commands. A GUI that reuses another process or starts through D-Bus can open outside the requested display. Use its independent-instance or separate-profile options. Each independent display follows the lifetime of its launch command.

## Report task status

Use [atowmctl](../python/tools/README.md) in shell hooks or import `atowm_tools` from Python. Both report to the workspace that launched the controller. The desktop package includes `atowmctl`. To install just the client, build `nix build .#tools` from the repository root.

```sh
atowmctl title "Review index rebuild"
atowmctl working
if make test; then
  atowmctl complete
else
  atowmctl failed
  atowmctl attention "Tests failed"
fi
```

Use `atowmctl ack` to clear an attention request. If the reporting controller exits while working, atowm marks the run stopped. The full `atowm` CLI accepts the same reports and prints the resulting sidebar section.

Use `atowm close` to close the calling workspace without a confirmation prompt, even if another workspace has focus. Save any work on independent displays first.

## Resume a session

By default, history saves the launch command, directory and latest title. Run `atowm remember` to replace that entry while the workspace is open. The directory defaults to the caller’s current directory. **Super+R** opens history.

This Bash exit hook saves a command to reopen the current checkout in Vim. It ignores further hangups during the save and disconnects from the closing terminal.

```bash
trap '
  trap "" HUP
  trap - EXIT
  exec atowm remember --title "Review sidebar" -- foot -e vim python/src/atowm/workspaces/rail.py </dev/null >/dev/null 2>&1
' HUP EXIT
```

For a session-aware controller, pass its resume arguments after `--`, including the terminal wrapper if needed. This example assumes the agent provides a session ID and a `resume` command.

```bash
atowm remember --cwd "$PWD" --title "Review sidebar" -- foot -e my-agent resume "$SESSION_ID"
```

atowm passes arguments directly to the program. The controller is responsible for restoring its conversation or application state. Other windows and split layouts are not replayed. Commands are stored in plain text in the user-only catalogue, so keep credentials out of arguments. A terminal exit hook has a five-second grace period for one final history write after its grant ends. Programs that exit abruptly may miss their hook. Run `atowm remember` as soon as a session ID is available if losing it would be costly.

## Independent displays

**Use trusted applications and agents.** The broker limits its own commands to the granted subtree. All processes still run as the same Unix user with ordinary access to that user's filesystem, session bus and discoverable sockets. A malicious process could bypass the broker. Use a separate OS account or VM for untrusted code. Agents targeting the same display share its seat.

Native tasks use the host Sway session. Run `atowm tree` or `atowm windows` to inspect the workspace. Use `wm`, `tab` and `split` while the native workspace has focus. For background input and screen capture, use an independent display.

Enable **Independent display** when creating a task. Its first application controls the workspace. Each new tab can control its own tile or the whole workspace. A grant follows the original tile and covers its descendants, including hidden tabs and future splits. To separate two agents, first split a tile, then launch each agent within one of the child tiles.

Inside the agent window, use **Ctrl+Alt+T** for a terminal tab, **Ctrl+Alt+H/V** for a split, **Ctrl+Alt+[ / ]** to switch tabs and **Ctrl+Alt+Q** to close a tab. Drag dividers to resize. **Ctrl+Alt+F** expands a focused tile and **Ctrl+Alt+Escape** restores its parent. These operations can be repeated at any depth. The window toolbar provides a command picker and scope selector.

```sh
atowm tree                            # JSON layout inside the grant
atowm tab foot                        # open in the background, returns app and tile IDs
atowm split horizontal foot
atowm tab --tile "$tile" foot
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
