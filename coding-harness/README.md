# Coding agents

Enable an agent in NixOS or install its flake package. Each includes the CLI
and workspace hooks. Choose the agent in the launcher or run its command.

| Agent | NixOS option under `programs.atowm` | Package | Command |
| --- | --- | --- | --- |
| Codex | `codex.enable` | `.#codex` | `atowm-codex` |
| OpenCode | `opencode.enable` | `.#opencode` | `atowm-opencode` |
| Claude Code | `claude-code.enable` | `.#claude-code` | `atowm-claude` |
| Antigravity | `antigravity.enable` | `.#antigravity` | `atowm-antigravity` |

For example, set `programs.atowm.claude-code.enable = true;` or run
`nix profile install .#claude-code`. Use `.package` to override the CLI.

## Multiple windows

Codex and OpenCode use their built-in background services. Closing a window
leaves the service running.

Open one terminal per agent. The timer runs until all turns finish.
Failed or stopped turns take priority over a green check. Antigravity
shows approval prompts only in its terminal.

One [controller](../docs/controllers.md) sets the workspace title and saves
its conversation for **Super+R**. OpenCode uses the conversation title.
Other agents may show the first 72 characters of your prompt in the sidebar
and history.

Another window can take over when the controller exits. If a terminal keeps
the lock, run `atowmctl unlock` there or close it.

## SSH projects

Press **Super+N**, enter `ssh://dev/home/sam/project` and launch the agent
from the desktop to share activity across windows.

- **OpenCode** runs its terminal UI locally. Install and sign in to OpenCode 2
  on the host. Enable SSH forwarding and use a key or unlocked agent.
  The UI reconnects without resending prompts. Active turns survive SSH
  drops while the host keeps the OpenCode service running.
- **Claude Code and Antigravity** run on the host. Install the
  same package on both machines and sign in on the host. Check the remote
  `PATH` with `ssh dev atowm-claude --version`, for example. After 20 seconds
  without a report, ATOWM marks active turns stopped. Reconnecting with zmx
  restores the latest state.
- **Codex** runs locally and connects to the host’s signed-in
  [Codex daemon](https://github.com/openai/codex/blob/rust-v0.177.4/codex-rs/app-server-daemon/README.md).
  Check support with `ssh dev codex app-server proxy --help`.
  Check History before retrying a turn.
