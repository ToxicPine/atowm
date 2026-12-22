# Codex workspaces

Set `programs.atowm.codex.enable = true;` and run `atowm-codex login` if needed.
Choose **Codex** in the launcher or run `atowm-codex` in a workspace terminal.
Codex reports progress when you start a turn. The workspace title can
include the first 72 characters of your prompt.

## Multiple windows

Open a separate terminal for each Codex or [OpenCode](../docs/controllers.md#opencode-example)
window. One agent takes the ordinary [controller lock](../docs/controllers.md).
Each window writes just its run state and attention message to a private
runtime directory on the desktop. The controller reads these snapshots,
sets the title and saves its own conversation for **Super+R**.

Any pending approval takes priority. Answering one window leaves other requests
intact. The timer continues while any turn is running. Once work ends, a
failed or stopped turn takes precedence over a green check. Closing a busy
window counts as stopped until a new turn starts.

If another application owns the lock, the agents keep their snapshots current
and retry automatically. When the controller exits or releases the lock,
another window can take over. The timer can restart during handoff.

A lock you acquired manually stays with that terminal. If an agent is killed
while its shell stays open, the terminal also keeps its grant. Restart the
agent there, run `atowmctl unlock` in that terminal or close the terminal.

## SSH projects

The host needs a compatible, signed-in Codex CLI, a POSIX shell and SSH key
or agent access. Check with `ssh dev codex app-server proxy --help`.
Press **Super+N**, enter `ssh://dev/home/sam/project` and choose **Codex**.

Launch Codex on the desktop to share activity across windows. Running
`atowm-codex` inside a remote project shell uses the shell’s single-controller
relay.

Outside ATOWM, supply the host and optional path directly. Set
`ATOWM_SSH_PORT` for a custom port.

```sh
ATOWM_SSH_DESTINATION=dev ATOWM_REMOTE_PATH=/home/sam/project atowm-codex
```

## Sessions

The TUI runs locally. Each window gets its own connection and working directory
on the project machine’s [Codex daemon](https://github.com/openai/codex/blob/rust-v0.177.4/codex-rs/app-server-daemon/README.md).
SSH carries remote traffic. Existing Codex hooks and configuration stay intact.

The daemon is experimental. Clients sharing an account and `CODEX_HOME` share
credentials, history and the daemon’s startup environment. Closing a window
leaves the daemon running. While disconnected, the local integration keeps
the last known state. When the TUI reconnects, it checks the resumed thread
and turn history for a missed completion. Closing the TUI stops tracking the
turn even if the daemon continues. Check History before retrying.

Without an SSH target, launches outside ATOWM, commands like `exec` and `login`,
and invocations starting with a flag bypass workspace reporting.
Use `programs.atowm.codex.package` to override the CLI.
