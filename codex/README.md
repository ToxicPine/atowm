# Codex workspaces

The desktop runs the Codex TUI in Kitty. Local projects use local Codex.
For an SSH project, the app-server runs as your account on the other host.
Use the same flake revision at both ends so the protocols match.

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

On a NixOS host with SSH and a systemd user manager, enable just the server.

```nix
{
  imports = [ atowm.nixosModules.codex ];
  programs.atowm.codex.server.enable = true;
}
```

Log in to the host, check that `atowm-codex-server` is on the noninteractive
SSH path and run `codex login` there. Use a key or an unlocked agent and
verify the host key before launching. In **Super+N** enter
`ssh://dev/home/sam/project`, then choose **Codex** in the launcher.
Omit the path for the remote home. The remote desktop package is optional.
For a direct connection outside the desktop, run

```sh
ATOWM_SSH_DESTINATION=dev ATOWM_REMOTE_PATH='/home/sam/project' atowm-codex
```

`ATOWM_SSH_PORT` is optional. SSH aliases and jump hosts work. The helper
resolves the project directory separately for each connection. The TUI
receives that absolute path with `--cd`. Avoid supplying a second directory
or remote address. To override the pinned CLI, set
`programs.atowm.codex.package` on both machines to a compatible package
supporting Unix transport, `app-server proxy` and `--no-daemon`.

Concurrent logins start the same `atowm-codex.service` through systemd.
Each client attaches via its own SSH stdio proxy. The private runtime
socket has no network listener. The workspace token stays on the desktop.
The service uses the user manager's environment, so configure tools and
credentials there or in Codex. The service stays available after the last
window closes until the user manager exits or you run
`systemctl --user stop atowm-codex`. That stops all attached clients.
Inspect startup failures with `journalctl --user -u atowm-codex`.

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
clients against a real app-server. The test replaces SSH and systemd startup
and requires no model credentials.
