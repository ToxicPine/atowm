# Codex workspaces

Enable the launcher in the ATOWM desktop module. To also offer Codex in the
workspace creator, add a [controller](../docs/controllers.md#initial-application).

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

Run `atowm-codex login` once. Then open **Codex** in the launcher or run
`atowm-codex` in a workspace terminal. `nix run .#codex` works without the module.

## SSH projects

The host needs a compatible Codex CLI with `codex login` done, a POSIX shell
and key or agent authentication. It needs no ATOWM package or service.
Check it with `ssh dev codex app-server proxy --help`.

In **Super+N** enter `ssh://dev/home/sam/project`, then launch **Codex**.
Omit the path for the remote home. Outside a workspace, name the project
yourself. `ATOWM_SSH_PORT` is optional.

```sh
ATOWM_SSH_DESTINATION=dev ATOWM_REMOTE_PATH=/home/sam/project atowm-codex
```

## What runs where

The TUI always runs locally. The launcher starts or reuses the
[native Codex daemon](https://github.com/openai/codex/blob/rust-v0.177.4/codex-rs/app-server-daemon/README.md)
on the project machine and gives each window its own proxy connection and
working directory. SSH carries remote traffic over stdio. The workspace
token stays with the launcher and existing Codex hooks stay in place.

Clients with the same account and `CODEX_HOME` share the daemon’s startup
environment, credentials and history. The daemon can update its own runtime
and keeps running after a window closes. Stopping it disconnects every
client. Its interface is experimental. Override the pinned CLI with
`programs.atowm.codex.package` if needed.

The launcher follows turns that this window starts in saved top-level
conversations. It reports progress, approval requests, failures and
completion, and **Super+R** resumes the conversation. The title can include
the first 72 characters of your prompt, so keep secrets out of it. After a
disconnect the workspace timer stops while the turn may continue. Check
History before retrying.

Local launches outside ATOWM, CLI commands such as `exec` and `login`, and
local invocations beginning with a flag go straight to Codex without
workspace reporting.
