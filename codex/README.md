# Codex workspaces

Enable the launcher with `programs.atowm.codex.enable = true;` in the
ATOWM desktop module. To also offer Codex in the workspace creator, set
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

Run `atowm-codex login` locally. Open **Codex** in the launcher or run
`atowm-codex` in a workspace terminal. The package is also available via
`nix run .#codex`. The desktop entry uses the supplied ChatGPT icon.

## SSH projects

Install a compatible Codex CLI on the host, run `codex login` there and
verify the host key. Check that `ssh dev codex app-server daemon --help`
and `ssh dev codex app-server proxy --help` work with a key or unlocked
agent. The host needs a POSIX shell and absolute POSIX paths. It needs
no ATOWM package or systemd service.

In **Super+N** enter `ssh://dev/home/sam/project`, then launch **Codex**.
Omit the path for the remote home. SSH aliases and jump hosts work.
To connect directly, optionally setting `ATOWM_SSH_PORT`, run

```sh
ATOWM_SSH_DESTINATION=dev ATOWM_REMOTE_PATH='/home/sam/project' atowm-codex
```

## What runs where

The TUI always runs locally. For a workspace session the launcher starts
or reuses the [native Codex daemon](https://github.com/openai/codex/blob/rust-v0.177.4/codex-rs/app-server-daemon/README.md)
on the project machine. Each window has a private proxy connection and
its own working directory. SSH carries remote traffic over stdio. The
workspace token stays with the launcher. Existing Codex hooks stay in place.

The daemon shares its startup environment, credentials and accessible history
across clients using the same account and `CODEX_HOME`. It can update its
own runtime. Closing one window leaves the daemon running. Inspect it with
`codex app-server daemon version`. Stopping it affects every attached client.
The daemon interface is experimental. Override the pinned desktop CLI with
`programs.atowm.codex.package` if needed.

The launcher follows turns started by this window in saved top-level
conversations. It reports progress, approval requests, failures and completion.
**Super+R** resumes the conversation. The title can include the first 72
characters of your prompt, so keep secrets out of it. After a disconnect
the workspace timer stops while the turn may continue. Check History before
retrying.

Local launches outside ATOWM, CLI commands such as `exec` and `login`, and
local invocations beginning with a flag go straight to Codex without
workspace reporting. For a tracked session use `atowm-codex`, an initial
prompt or `atowm-codex resume`. The launcher supplies `--remote` and `--cd`.
