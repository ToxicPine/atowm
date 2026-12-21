# atowm

atowm is a task-oriented Sway session for NixOS. Each workspace opens apps in its own project directory or Git worktree. The sidebar shows what’s running and what needs attention.

Workspaces stay in the sidebar across logins. A controller can save a separate history entry with `atowm remember` or a [resume hook](docs/controllers.md#resume-a-session).

To try atowm in a window on a Linux Wayland desktop, run `nix run .#nested` from this checkout or [install the nested package](nested/README.md#install-on-nixos) for your app launcher.

## Install

[Add the workstation module or install a reference system](docs/workstation.md) on x86-64 or Arm64.

### Add the session to an existing system

Add the private repository to your system flake using SSH.

```nix
inputs.atowm.url = "git+ssh://git@github.com/ToxicPine/atowm.git";
```

Include `atowm` in your flake’s output arguments and add the module to `nixosSystem`.

```nix
modules = [
  ./configuration.nix
  atowm.nixosModules.default
  { programs.atowm.enable = true; }
];
```

Rebuild and select **atowm** at login, or run `atowm-session` from a TTY. Plain Sway stays available.

## First workspace

You start in a Home workspace. Press **Super+Return** to open a terminal in your home directory.

Press **Super+N** and type a project name or directory. Press **Enter** to choose a checkout or worktree, or **Ctrl+Enter** to open it with defaults. **Super+Shift+N** opens another Home workspace with a terminal.

| Shortcut | Action |
| --- | --- |
| Super+Return | Open a terminal |
| Super+D | Launch an app |
| Hold Super | Browse with ↑/↓, release to switch, Esc to cancel |
| Super+Space | Search workspaces |
| Super+B | Show or hide the sidebar |
| Super+C | Open system controls |
| Super+Shift+Q | Close the workspace |
| Super+R | Reopen from history |
| Super+/ | Show all shortcuts |

The first terminal owns the [controller lock](docs/controllers.md). It can update the sidebar and [control background windows](docs/controllers.md#background-control). Close it or run `atowmctl unlock`, then run `atowmctl lock` in another terminal to take over.

The [desktop guide](docs/desktop.md) covers panes, tabs, monitors, [wallpaper](docs/desktop.md#wallpaper) and notifications. See the [OpenCode example](docs/controllers.md#opencode-example) for automatic titles, timers and attention requests using [atowmctl](tools/README.md).

## Optional features

The WM installs Kitty with the [atowm theme](docs/desktop.md#kitty-and-nushell). Set `programs.atowm.kitty.enable = false;` to keep your own terminal styling.

| NixOS option (off by default) | Effect |
| --- | --- |
| `programs.atowm.plymouth.enable` | [Boot splash and disk unlock theme](docs/login.md) |
| `programs.atowm.login.enable` | [Graphical login with greetd and PAM](docs/login.md) |
| `programs.atowm.nushell.enable` | [Nushell as the default shell with its own theme](docs/desktop.md#kitty-and-nushell) |
| `programs.atowm.waterfall.enable` | [Skydive screen sharing and remote control](docs/desktop.md#skydive) |

Disable any other display manager before enabling the login module.

## Development

The [uv workspace](pyproject.toml) shares one lockfile across the [desktop](atowm/README.md), [CLI](tools/README.md), [common library](common/src/atowm_common) and the [Kitty](kitty-theme) and [Nushell](nushell-theme) theme generators. Run `nix develop` from the repository root and `nix flake check` on Linux.

Build components separately with `nix build .#tools`, `nix build .#gtk4-theme`, `nix build .#kitty-theme`, `nix build .#nushell-theme` or `nix build .#waterfall`. [Waterfall](skydive/README.md) lives in `skydive/`.
