# Coding agents in ATOWM

Enable the launchers you use under `programs.atowm`. Each includes its CLI and
workspace integration. Select the agent in the launcher or run its command in
a workspace terminal. The ordinary CLI commands stay unchanged.

| Agent | NixOS option under `programs.atowm` | Flake package | Command |
| --- | --- | --- | --- |
| Codex | `codex.enable` | `.#codex` | `atowm-codex` |
| OpenCode | `opencode.enable` | `.#opencode` | `atowm-opencode` |
| Claude Code | `claude-code.enable` | `.#claude-code` | `atowm-claude` |
| Antigravity CLI | `antigravity.enable` | `.#antigravity` | `atowm-antigravity` |

The packages support Linux on x86-64 and Arm64, and Apple Silicon Macs.
For example, set `programs.atowm.claude-code.enable = true;` or install the
package with `nix profile install .#claude-code`. Keep the command on
`PATH` so **Super+R** can resume the conversation. Use the corresponding
`.package` option to override the pinned CLI.

A turn starts the workspace timer. OpenCode uses the conversation title.
Codex, Claude Code and Antigravity can show the first 72 characters of the
prompt in the sidebar and history. A green check means the agent finished
its turn. Check the conversation for the result of the work.

## Plugins

The launchers load plugins for their own processes. No plugin files need
to be copied into your project or home directory.

- OpenCode 2 uses a standalone server per window. Each pending permission
  request keeps the attention alert active.
- Claude Code loads a session plugin with `--plugin-dir`. Its permission alert
  clears when the tool batch finishes or the turn ends.
- Antigravity loads hooks from a read-only Nix store directory added with
  `--add-dir`. Its native hooks report model activity, completion, cancellation
  and failure. Approval prompts appear only in the terminal.

## Multiple windows

Open a separate terminal for each agent. One agent takes the ordinary
[controller lock](../docs/controllers.md).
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

Press **Super+N**, enter `ssh://dev/home/sam/project` and choose the agent
on the desktop to share activity across windows. Running a launcher inside
a remote project shell uses that shell’s single-controller relay.

For OpenCode, Claude Code and Antigravity, install the same flake package
on both machines. The host must be able to find the launcher on its SSH
`PATH`, for example with `ssh dev atowm-claude --version`. Sign in on the
host. The TUI runs there and sends activity snapshots to the desktop.
After 20 seconds without an active report the desktop clears any alert and
shows a stopped turn. With zmx, reconnecting restores the latest state even
if the turn finished offline while the TUI stayed open.

Codex needs a compatible, signed-in Codex CLI on the host, a POSIX shell
and SSH key or agent access. Check with `ssh dev codex app-server proxy --help`.
Run `atowm-codex login` for local projects if needed.

Outside ATOWM, supply the host and optional path directly. Set
`ATOWM_SSH_PORT` for a custom port.

```sh
ATOWM_SSH_DESTINATION=dev ATOWM_REMOTE_PATH=/home/sam/project atowm-codex
```

## Codex sessions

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
