# Codex workspaces

The desktop runs the Codex TUI in Kitty. Local projects use local Codex.
For an SSH project, the app-server runs as your account on the other host.
The host needs a compatible Codex CLI and a POSIX shell on the SSH path.

## Desktop

Import `atowm.nixosModules.wm` (also included in `default`) and set
`programs.atowm.codex.enable = true;` to install the launcher. To also
offer Codex in the **Open with** menu for local projects, add it to your
[controllers](../docs/controllers.md#initial-application).

```nix
programs.atowm = {
  enable = true;
  codex.enable = true;
  controllers = {
    Codex = [ "kitty" "--" "atowm-codex" ];
    Terminal = [ "kitty" ];
  };
};
```

The package is also available as `nix run .#codex`. The desktop entry uses
the ChatGPT application icon from the supplied Codex integration.

Run `atowm-codex login` for local authentication. Without an SSH destination
or workspace grant the wrapper executes the packaged CLI with your arguments.
Inside a local workspace it adds per-launch command hooks and uses
`--no-daemon` so another session cannot inherit the event channel. Review
and trust the five `atowm-codex-hook` entries in Codex's `/hooks` menu if
prompted. Existing Codex configuration and hooks stay in place.

## SSH host

Install Codex on the host and run `codex login` there. Verify the host key
and check that `ssh dev codex app-server daemon --help` and
`ssh dev codex app-server proxy --help` work with a key or unlocked agent.
Linux and macOS hosts can use the regular Codex installation. The connector
uses `sh` and absolute POSIX paths. It does not support Windows-native shells.

On NixOS, use `environment.systemPackages = [ pkgs.codex ];` if your
package set provides both commands. The host needs no ATOWM module,
helper or systemd user service.

In **Super+N** enter `ssh://dev/home/sam/project`, then choose **Codex**
in the launcher. Omit the path for the remote home. For a direct connection
outside the desktop, run

```sh
ATOWM_SSH_DESTINATION=dev ATOWM_REMOTE_PATH='/home/sam/project' atowm-codex
```

`ATOWM_SSH_PORT` is optional. SSH aliases and jump hosts work. Each SSH
connection runs `codex app-server daemon start` in the login directory.
Codex starts or reuses its daemon for that account and `CODEX_HOME`. Each
client resolves its own project directory and passes it to the local TUI
with `--cd`. Avoid supplying a second directory or remote address.
`codex app-server proxy` connects each client to the daemon over SSH stdio.
ATOWM opens no TCP listener and keeps the workspace token on the desktop.

The daemon inherits its startup environment and may also serve other Codex
clients. Closing a window disconnects its proxy and leaves the daemon running.
Use `codex app-server daemon version` on the host to inspect it.
`codex app-server daemon stop` affects **every attached client**. Codex
manages its own runtime and may install or update a copy under `CODEX_HOME`.
The [native daemon interface](https://github.com/openai/codex/blob/rust-v0.177.4/codex-rs/app-server-daemon/README.md)
is experimental. Use compatible CLI versions at both ends. The NixOS option
`programs.atowm.codex.package` overrides the pinned CLI.

## Reporting and history

The controlling window reports the first prompt as the title (up to 72
characters), starts the timer on submission and requests attention for
approvals. Interrupting a turn clears attention and stops the timer.
A stop hook or successful remote turn reports completion. For local model
errors, Codex can skip the stop hook. While a local turn is active, the
wrapper checks new records in that session's transcript for a final error
on the same turn. It sends only the failure status to ATOWM. Ephemeral
sessions, temporary title generation and subagents leave the title and
resume entry untouched.

The remote observer follows explicit thread renames, failures and interruptions
for turns started by this client in saved, top-level conversations. Losing the
connection clears the workspace's active status. The TUI may keep showing a
spinner while reconnecting, and the remote turn may still be running.
Reopen with **Super+R** to inspect it before retrying.

The title and session ID are saved in local workspace history. Keep secrets
out of the first prompt. Resume opens the local TUI against the original
project and session. Windows have separate controller grants and event
streams. All sessions under one Unix account share Codex settings, credentials
and accessible conversation history. Use separate accounts for security
boundaries.

Run `nix build .#checks.aarch64-linux.codex` (or substitute your Linux
system) to exercise the packaged CLI, hook composition and two simultaneous
clients against a real daemon and proxies. The test substitutes a local
shell for SSH, uses an isolated Codex home and requires no model credentials.
