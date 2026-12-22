# Codex workspaces

Set `programs.atowm.codex.enable = true;` and run `atowm-codex login` if needed.
Choose **Codex** in the launcher or run `atowm-codex` in a workspace terminal.
Codex requests control for that terminal when a turn starts. If another
terminal owns the lock, Codex keeps running and retries on the next turn.

When Codex [controls the workspace](../docs/controllers.md), it reports progress
and approval requests and saves the conversation for **Super+R**. The title
can include the first 72 characters of your prompt.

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
leaves the daemon running. A disconnected turn can continue after the workspace
timer stops. Check History before retrying.

Without an SSH target, launches outside ATOWM, commands like `exec` and `login`,
and invocations starting with a flag bypass workspace reporting.
Use `programs.atowm.codex.package` to override the CLI.
