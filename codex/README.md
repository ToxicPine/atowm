# Codex workspaces

Set `programs.atowm.codex.enable = true;` and run `atowm-codex login` if needed.
Choose **Codex** in the launcher or run `atowm-codex` in a workspace terminal.
Each Codex window [shares progress](../docs/controllers.md#share-progress-across-windows)
with other Codex and OpenCode windows. Any pending approval takes priority.
The workspace stays busy until the last running turn ends. A separate
exclusive lock still blocks reporting. Codex retries on the next turn.

The first participant sets the workspace title and saves its conversation
for **Super+R**. The title can include the first 72 characters of your prompt.

## SSH projects

The host needs a compatible, signed-in Codex CLI, a POSIX shell and SSH key
or agent access. Check with `ssh dev codex app-server proxy --help`.
Press **Super+N**, enter `ssh://dev/home/sam/project` and choose **Codex**.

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
leaves the daemon running. During a connection loss, the sidebar keeps the
last known state. When the TUI reconnects, atowm checks the same turn in the
resumed thread and its history. Closing the TUI stops tracking that turn.
The daemon can still finish it, so check History before retrying.

Without an SSH target, launches outside ATOWM, commands like `exec` and `login`,
and invocations starting with a flag bypass workspace reporting.
Use `programs.atowm.codex.package` to override the CLI.
