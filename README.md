# atowm

<!-- prettier-ignore -->
> [!WARNING]
> atowm is highly experimental. Expect bugs and breaking changes.

atowm is a task-oriented window manager for NixOS, built on Hyprland. Each
workspace can report the status of the work being done therein, such as when a
task finishes or needs your input.

When you open a new workspace, you can create a Git worktree or choose an
existing one. Terminals and apps start in that worktree by default.

atowm also lets agents take screenshots, click and type in background windows
without interrupting your work.

Use it like a regular tiling window manager, or open the sidebar to follow
several tasks at once.

It looks like GNOME and follows your light or dark style and accent color. The
`prophecy` [theme](atowm/README.md#themes) has brushed steel, burgundy panels and
cyan highlights, inspired by 2Advanced Prophecy v4.

[Try it in a window](#try-it-in-a-window) · [Install on NixOS](#install) ·
[Desktop guide](docs/desktop.md) · [Remote workspaces](docs/remote.md)

You start on an empty Home workspace. Press `Super+Return` for a terminal, then
`Super+D` to pick a browser from the app launcher. atowm tiles the two
windows side by side.

Press `Super+Shift+N` for a fresh Home workspace. `Super+Space` opens the
workspace switcher. `Super+Tab` takes you straight back to the browser and
terminal. New workspaces start empty unless you choose a
[workspace preset](docs/controllers.md#workspace-presets).

## See what’s happening elsewhere

Press `Super+B` to open the sidebar. A timer shows how long a task has been
running. A green check means it’s done, and an amber mark means it needs your
input.

Run `atowmctl lock` in the terminal you want to
[control the workspace](docs/controllers.md). Programs you start there can
update the sidebar even after you switch away. Try these commands one at a time.

```sh
atowmctl lock
atowmctl title -- "Audio settings"
atowmctl working
atowmctl attention -- "Choose an input device"
atowmctl ack
atowmctl complete
```

`working` starts the timer. `attention` brings the workspace back to Active and
sends a notification. `ack` clears the request, and `complete` stops the timer
and adds the check mark. You can use the
[same commands in a script](docs/controllers.md#report-task-status).

## Give a workspace its own folder

On Home, new terminals start in your home directory. Press `Super+N` to choose a
project or enter a path. That folder becomes the default starting directory for
terminals and apps in the new workspace.

With Git, each workspace can have its own worktree. Suppose you’re writing the
desktop guide and want to check the keyboard shortcuts on `main` without
disturbing your edits.

Press `Super+N`, select atowm and press `Enter`. Name the workspace “Review
keyboard shortcuts”, choose “New worktree” from `main` and click Create.
Press `Super+Return` to open a terminal in the fresh checkout. “Desktop guide”
still uses your original checkout.

You can also use the current checkout or an existing worktree. Home and project
workspaces stay in the list across logins, even after you close their last
window. Windows and layouts last only for the session.

## Control a second window from the first

To [control another window](docs/controllers.md#background-control), run
`atowmctl lock && atowm split horizontal -- kitty` in the project terminal.
A second terminal opens on the right. Run `atowm windows` to see both IDs.

Start [`atowm-opencode`](docs/controllers.md#opencode-example) in the first
terminal. Try this with a model that can read images.

> Which shortcut opens the workspace switcher? Use `atowm` to search the
> shortcuts in the terminal on the right, then read the result from a screenshot.

ATOWM shows the conversation title and timer and alerts you to approval requests.
Press `Super+R` to [resume](docs/controllers.md#resume-a-session).
[Codex, OpenCode, Claude Code and Antigravity](coding-harness/README.md)
can share a workspace locally or over SSH.

## Try it in a window

On a Linux Wayland desktop with Nix, run this from the repository root.

```sh
nix run .#nested
```

The [nested session](nested/README.md) keeps its own workspace history and
shares your files. Press `Super+/` for keyboard shortcuts. If your desktop
intercepts one, add `Alt`. Close the window to exit.

## Install

### Add the session to an existing system

Add atowm to your NixOS flake over SSH.

```nix
inputs.atowm.url = "git+ssh://git@github.com/ToxicPine/atowm.git";
```

Include `atowm` in your flake’s output arguments and add the module to
`nixosSystem`.

```nix
modules = [
  ./configuration.nix
  atowm.nixosModules.default
  { programs.atowm.enable = true; }
];
```

From your system flake directory, rebuild with your NixOS configuration name in
place of `my-host`.

```sh
sudo nixos-rebuild switch --flake .#my-host
```

Log out and select atowm at login, or run `atowm-session` from a TTY.

For a full workstation or a fresh install on x86-64 or Arm64, see the
[workstation guide](docs/workstation.md).

[Configure keyboard shortcuts](docs/keybindings.md) with
`programs.atowm.keybindings`, the [look](atowm/README.md) with
`programs.atowm.theme` and anything else in Hyprland with
`programs.atowm.extraConfig`.

### Optional features

atowm installs Kitty with the [atowm theme](docs/desktop.md#kitty-and-nushell).
Set `programs.atowm.kitty.enable = false;` to keep your own terminal styling.

| NixOS option (off by default)     | Effect                                                                               |
| --------------------------------- | ------------------------------------------------------------------------------------ |
| `programs.atowm.plymouth.enable`  | [Boot splash and disk unlock theme](docs/login.md)                                   |
| `programs.atowm.login.enable`     | [Graphical login with greetd and PAM](docs/login.md)                                 |
| `programs.atowm.nushell.enable`   | [Nushell as the default shell with its own theme](docs/desktop.md#kitty-and-nushell) |
| `programs.atowm.clipboard.enable` | [Search and restore recent text and images](docs/desktop.md#clipboard-history)       |
| `programs.atowm.takeAction.enable` | [Take Action and its private Codex runtime](docs/desktop.md#take-action) (enabled by default on the workstation) |
| `programs.atowm.sshHosts`         | [SSH hosts to offer for workspaces and Take Action](docs/remote.md)                  |
| `programs.atowm.waterfall.enable` | [Skydive screen sharing and remote control](docs/desktop.md#skydive)                 |

Disable any other display manager before enabling the login module.

## Standalone screen history

[**hyprland-rewind**](hyprland-rewind) stores compressed window updates and
timed desktop events in rolling MKV clips. It works in any Hyprland session. Run
`nix run .#hyprland-rewind -- record` and save them from another terminal with
`nix run .#hyprland-rewind -- snapshot ./recent`. Use `hyprland-rewind window`
to extract pixels from the private Zstd tracks.

## Development

Run `nix develop` from the repository root and `nix flake check` on Linux. The
[desktop](atowm/README.md) is a Rust workspace with a Hyprland plugin in C++. The
[uv workspace](pyproject.toml) shares a lockfile across the
[CLI](tools/README.md), [Take Action’s helper](action), [remote host](remote),
[VNC viewer](viewer), [common library](common/src/atowm_common) and the
[Kitty](kitty-theme) and [Nushell](nushell-theme) theme generators. The
[Prophecy theme](prophecy-theme) is files only.

Build components separately with `nix build .#remote`, `nix build .#viewer`,
`nix build .#tools`, `nix build .#nested`, `nix build .#gtk4-theme`,
`nix build .#kitty-theme`, `nix build .#nushell-theme`,
`nix build .#prophecy-theme` or `nix build .#waterfall`. [Waterfall](skydive/README.md) lives in `skydive/`.

## License

atowm is licensed under the [MIT License](LICENSE).
