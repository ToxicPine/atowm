# atowm on Hyprland

A second atowm session, written in Rust with [relm4](https://relm4.org), GTK 4 and libadwaita. It uses the same workspaces, shortcuts and `atowmctl` commands as the [Sway session](../atowm/README.md), so you can log in to either one and carry on.

```nix
programs.atowm = {
  enable = true;
  hyprland = {
    enable = true;
    theme = "adwaita"; # or "prophecy", the Sway session's look
    colorScheme = "system"; # or "light", "dark"
    extraConfig = ''
      hl.monitor({ output = "eDP-1", mode = "preferred", position = "auto", scale = 1.5 })
    '';
  };
};
```

Rebuild and choose **atowm (Hyprland)** at login, or run `atowm-hyprland-session` from a TTY. The `keybindings`, `sidebar`, `topBar`, `notifications` and `polkitAgent` settings apply to both sessions. `extraConfig` is Lua, added after atowm’s [own Hyprland settings](session.nix).

Kitty keeps the [atowm terminal theme](../docs/desktop.md#kitty-and-nushell) in both sessions. Set `programs.atowm.kitty.enable = false;` for Kitty’s own colours.

## What’s missing

These work in the Sway session only:

- the tray, clipboard history, Take Action, Skydive and the camera switch
- workspace presets, the greeter’s motion handoff, wallpaper options and the nested session
- remote applications and viewer recovery. SSH terminals work
- `atowm` commands that act on background windows (`capture`, `type`, `key`, `click`, `drag`, `scroll`), `swap`, `place`, `resize`, `--anchor`, `refresh-apps` and `close begin`. They fail with an error that says so
- the pane and tab guides, stacked layouts, and focusing a parent or child container
- title bars on single windows. Tab groups have one

**New Workspace** offers the current checkout or a new worktree. To open an existing worktree, enter its path. A new worktree starts from the last fetched commit of a remote branch.

## Themes

A theme is a folder with a `theme.toml`. The session looks for `<theme>/theme.toml` in `~/.local/share/atowm/themes`, then in `atowm/themes` in each of the `XDG_DATA_DIRS`. If a theme can’t load, the session starts with the default one and a notification explains the problem.

Styles stack in this order:

1. libadwaita’s stylesheet, with the user’s colour scheme and accent colour
2. [base.css](crates/theme/src/base.css), the layout, which only refers to libadwaita’s variables and style classes
3. the theme’s palette, as CSS variables
4. the theme’s `style.css`

The [default theme](themes/adwaita/theme.toml) is just a name. To adjust it, copy the file and add only what you want to change.

```toml
name = "Mine"
color-scheme = "dark"    # leave out to follow the user
palette = "palette.json" # { "ui": { "role": "#rrggbb" } }

[metrics]
sidebar-width = 280

[icons]
branch = "my-branch-symbolic" # from icons/my-branch-symbolic.svg

[windows]
gap = 4
active-border = "accent" # or a palette role, or { light = "#…", dark = "#…" }
```

| Key | Contents |
| --- | --- |
| `[metrics]` | [Sizes that code needs](crates/theme/src/lib.rs). CSS sets the rest |
| `[icons]` | A picture for any [icon role](crates/theme/src/icons.rs). The default is Adwaita’s symbolic icon |
| `[windows]` | [Gaps, borders, corners, background and tab bars](crates/theme/src/windows.rs), which Hyprland draws |
| `painter` | `enamel` draws [frames that join across widgets](crates/theme/src/enamel.rs) |
| `backdrop` | `true` adds a surface with the CSS class `backdrop` behind the windows |

[Prophecy](themes/prophecy) uses every part. The Nix package adds its palette and images from the [shared palette](../common/palette.nix) and art.

Adwaita’s symbol for running work is a spinner. The session uses a [still ring](crates/theme/resources/icons/scalable/status/atowm-running-symbolic.svg) on the same 16-pixel grid instead. A running task then redraws only when its timer changes.

## Translations

Messages are marked with `tr!` and `trn!`, with the English text as the key. They follow `LANGUAGE` and the locale. After changing a message, run `po/update.sh` and translate the new entries in every `po/*.po`. To add a language, create `po/<language>.po` with `msginit`. The build compiles translations into the binary, and the `hyprland-session` check fails if one is out of date.

## Code

| Crate | Purpose |
| --- | --- |
| [core](crates/core) | The task catalogue, settings, shortcuts, SSH addresses and control protocol. No GTK |
| [hypr](crates/hypr) | Typed Hyprland state, events and commands |
| [services](crates/services) | Audio, network, Bluetooth, battery, brightness, power modes, logind and the notification server |
| [theme](crates/theme) | Theme files, styles, icons and painters |
| [i18n](crates/i18n) | Translated messages |
| [shell](crates/shell) | The session, the control socket and everything on screen |

The shell runs on one GTK main loop. Hyprland’s event socket, D-Bus signals and PulseAudio subscriptions wake it, and nothing polls. Each service publishes a `State` that replays its last reading to new subscribers, so a dialog opens with what is already known. A reading is unknown until the service answers, then ready or unavailable.

[Session](crates/shell/src/session.rs) owns the catalogue and keeps one named Hyprland workspace per task. It reads the compositor again after an event, then publishes a `View` that the sidebar and bars draw. Shortcuts that depend on the focused workspace wait for that read.

## Development

```sh
nix develop .#hyprland
cd hyprland
cargo clippy --workspace --all-targets
cargo test --workspace
```

Inside a Hyprland session without another shell, run `ATOWM_THEME_PATH=$PWD/themes cargo run`. `ATOWM_LOG=debug` prints more to stderr as JSON Lines. Prophecy needs the images that the Nix package adds. Copy them from `result/share/atowm/themes/prophecy` after `nix build .#hyprland`.

`nix build .#hyprland` builds the package. The `hyprland` and `hyprland-session` checks run the tests, check the generated Hyprland configuration and compare the bundled shortcuts with the [shared catalogue](../atowm/keybindings.nix).
