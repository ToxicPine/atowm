# atowm

A task-oriented Sway session for NixOS. Each workspace pairs a project directory with a terminal or coding agent. Open the current checkout, use an existing Git worktree, or create a branch and worktree for the task.

The sidebar shows what’s running and what needs attention. Close a workspace when you’re done. History can reopen its controller in the same directory.

## Install

Add the private repository to your system flake using an SSH key with read access.

```nix
inputs.atowm.url = "git+ssh://git@github.com/ToxicPine/atowm.git";
```

Include `atowm` in your flake’s output arguments. In `nixosSystem`, keep your existing modules and add the session.

```nix
modules = [
  ./configuration.nix
  atowm.nixosModules.default
  { programs.atowm.enable = true; }
];
```

Rebuild and select **atowm** at login, or run `atowm-session` from a TTY. Your regular Sway session stays available.

## Get started

Press **Super+N**. Hit **Enter** for a temporary terminal at Home, or type a project name or directory. Select the project, choose a checkout and controller, then press **Ctrl+Enter** to launch.

| Shortcut | Action |
| --- | --- |
| Super+Return / Super+D | Open a terminal or app in the workspace directory |
| Super+J | Search open workspaces |
| Super+H / Super+V / Super+T | Open a terminal beside, below or in a tab |
| Super+[ / Super+] | Switch tabs |
| Super+Shift+Q | Close the workspace |
| Super+R | Reopen a workspace from history |
| Super+/ | Show all shortcuts |

Hold **Super+G** for workspaces, **Super+P** for panes or **Super+Backtick** for tabs. Press a corner number to focus it, or use the arrows and **Enter**. Release **Super** to cancel.

## Guides

- [Desktop](docs/desktop.md) covers worktrees, windows, monitors, notifications and the optional Nushell theme.
- [atowmctl](python/tools/README.md) reports titles, run states and attention requests from shell or Python hooks.
- [Controllers](docs/controllers.md) covers status updates, resume hooks and independent displays for trusted agents.
- [Python project](python/README.md) covers the standalone flake, development shell and tests.

Run `nix flake check` on Linux to test the package, Sway session and NixOS modules.
