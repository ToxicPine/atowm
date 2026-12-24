# atowm desktop

The desktop is written in Rust with [relm4](https://relm4.org), GTK 4 and libadwaita. It runs on Hyprland, with a [plugin](plugin) for the window layouts.

```nix
programs.atowm = {
  enable = true;
  theme = "adwaita"; # or "prophecy"
  colorScheme = "system"; # or "light", "dark"
  extraConfig = ''
    hl.monitor({ output = "eDP-1", mode = "preferred", position = "auto", scale = 1.5 })
  '';
};
```

`extraConfig` is Lua, added after atowm’s [own Hyprland settings](nix/session.nix). The [desktop guide](../docs/desktop.md) covers everyday use, and [atowm in a window](../nested/README.md) how to try it from another desktop.

## Dialogs

Dialogs follow the [GNOME guidelines](https://developer.gnome.org/hig/), with one exception for the keyboard.

| Place | What goes there |
| --- | --- |
| Start of the title bar | **Back**, a button that leads somewhere else, such as **Browse**, or the switch for what the dialog shows |
| End of the title bar | **Close**, and nothing else to press. A spinner beside it while the dialog waits for something |
| Above the footer | The names of the pages, if there are several. ← and → go from one to the next |
| Footer | The keys that work now, then the main action |

The footer is the exception. The guidelines put the main action at the end of the title bar. Here it sits beside its key.

- There is at most one main action. It never navigates, and it turns insensitive instead of changing its label.
- The main action finishes the dialog. In a list, choosing a row does that, so the button is for the whole list, such as **Clear All**. It’s destructive if it removes things: red in `adwaita`, the same blue as the others in `prophecy`. Settings that apply at once have no main action.
- Labels name things. There are no captions that explain a control or what is about to happen, and no summary below a form. Each row shows its own value.
- An error is a notification. It says what to do and appears above the dialog, even with Do Not Disturb on. Other notifications wait until the dialog closes.
- An entry with content opens in place when it’s selected, with its actions below. Nothing previews it elsewhere.
- A question with two or three answers is a standard alert dialog.

Build dialogs with [`frame::Page`](crates/shell/src/ui/kit/frame.rs). It has one slot for each of these places and no other way to add a button.

## Top bar

The bar has two ends: the connections, and everything else up to the clock. Each end holds sections, and a section holds items that belong together. [`bar::section`](crates/shell/src/ui/desktop/bar/section.rs) hides a section while all its items are hidden, so new items need no code for gaps or dividers.

- Every item has the class `bar-item`, which alone sets its height and the space around it. What a button shows is centred.
- A theme draws dividers with `.bar-section + .bar-section`. GTK skips hidden sections there, so dividers only ever stand between two visible ones. `prophecy` has them, `adwaita` doesn’t.
- [`Room`](crates/shell/src/ui/desktop/bar/mod.rs) says what fits beside the sidebar, and every item follows it. The bar first tightens its gaps, then drops the date, then shows pictures instead of names. Tray icons that don’t fit move behind one button.
- While Super is down, the workspace’s title takes the bar’s place. It has the same ends, sections and items, and its text starts at the same place in every workspace.

## Text and icons

Everything with a title uses the same few parts from the [kit](crates/shell/src/ui/kit), so a change to one applies everywhere.

- Lines go from what something is to where it is: project or app, title, what needs attention, then the branch and server.
- Text has four sizes: details, text, titles and numbers. Give a label libadwaita’s `caption`, nothing, `title-4` or `title-2`, never a size of its own. Weights are normal or bold. `prophecy` sets its four sizes in [one block](../prophecy-theme/style.css).
- Lines are `--line-gap` apart, whether they are [separate labels or one that wraps](crates/shell/src/ui/kit/text.rs). Things on one line are `--word-gap` apart. [base.css](crates/theme/src/base.css) sets both.
- An icon that comes and goes has a slot of its own, so the text beside it never moves.
- Red or amber on the first line means that something is urgent.
- An app’s icon keeps its own colours when it’s large, as in Applications. One as small as text is [symbolic if the app has that](crates/shell/src/ui/kit/pictures.rs), as in the tray and on notifications, and otherwise the usual icon.

## Themes

A theme is a folder with a `theme.toml`. The session looks for `<theme>/theme.toml` in `~/.local/share/atowm/themes`, then in `atowm/themes` in each of the `XDG_DATA_DIRS`. On NixOS, list packages that have `share/atowm/themes/<theme>` in `programs.atowm.themePackages`. If a theme can’t load, the session starts with the default one and a notification explains the problem.

Styles stack in this order:

1. libadwaita’s stylesheet, with the user’s colour scheme and accent colour
2. [base.css](crates/theme/src/base.css), the shell’s structure, which only refers to libadwaita’s variables and style classes
3. the theme’s palette, as CSS variables
4. the theme’s `style.css`

The default theme, `adwaita`, sets nothing and needs no folder. To make one of your own, set only what you want to change. The folder’s name is what `theme` selects.

```toml
color-scheme = "dark"    # leave out to follow the user
palette = "palette.json" # { "ui": { "role": "#rrggbb" } }

[layout]
sidebar-width = 280

[icons]
branch = "my-branch-symbolic" # from icons/my-branch-symbolic.svg

[windows]
gap = 4
active-border = "accent" # or a palette role, or { light = "#…", dark = "#…" }
```

| Key | Contents |
| --- | --- |
| `[layout]` | [Where the parts stand and what they contain](crates/theme/src/lib.rs), such as a sidebar of the full height. CSS sets the rest |
| `[icons]` | A picture for any [icon role](crates/theme/src/icons.rs). The default is Adwaita’s symbolic icon |
| `[windows]` | [Gaps, borders, corners, background, tabs and titles](crates/theme/src/windows.rs), which Hyprland draws |
| `backdrop` | `true` adds a surface with the CSS class `backdrop` behind the windows |

Remote windows open in a [viewer](../viewer) that runs on GTK 3. The session writes it a stylesheet with libadwaita’s current colours, the palette’s roles as named colours and the theme’s `viewer.css`, if there is one. Its [messages](../viewer/src/atowm_viewer/status.css), such as **Reconnecting**, then match the desktop and change with it.

A theme has no code. The style classes to write rules for are in `base.css`, and the [sidebar](crates/shell/src/ui/desktop/sidebar.rs) and [bar](crates/shell/src/ui/desktop/bar/mod.rs) list how theirs nest. Run the session with `GTK_DEBUG=interactive` to look at them live.

[Prophecy](../prophecy-theme) is a theme package that uses every part. `theme = "prophecy"` installs it with its fonts. What CSS can’t draw is an SVG in its [`art`](../prophecy-theme/art) folder, with palette roles such as `$enamelLight` for colours. The [package](../prophecy-theme/package.nix) renders each one at 1× and 2× and adds the [shared palette](../common/palette.nix). Without NixOS, build it with `nix build .#prophecy-theme` and link `result/share/atowm/themes/prophecy` into `~/.local/share/atowm/themes`.

Adwaita’s symbol for running work is a spinner. The session uses a [still ring](crates/theme/resources/icons/scalable/status/atowm-running-symbolic.svg) on the same 16-pixel grid instead. A running task then redraws only when its timer changes.

## Translations

Messages are marked with `tr!` and `trn!`, with the English text as the key. They follow `LANGUAGE` and the locale. After changing a message, run `po/update.sh` and translate the new entries in every `po/*.po`. To add a language, create `po/<language>.po` with `msginit`. The build compiles translations into the binary, and the `session` check fails if one is out of date.

## Code

| Part | Purpose |
| --- | --- |
| [core](crates/core) | The task catalogue, settings, shortcuts, SSH addresses and control protocol. No GTK |
| [hypr](crates/hypr) | Typed Hyprland state, events and commands |
| [services](crates/services) | Everything outside the shell: audio, network, Bluetooth, battery, displays, cameras, logind, notifications, the tray, the clipboard, Codex, SSH and Skydive |
| [theme](crates/theme) | Theme files, styles and icons |
| [i18n](crates/i18n) | Translated messages |
| [shell](crates/shell) | The session, the control socket and everything on screen |
| [plugin](plugin) | A Hyprland plugin in C++ with nested splits, tabs and stacks, their titles, and input for windows in the background |

In the shell, [`ui/kit`](crates/shell/src/ui/kit) has the parts that everything is made of, [`ui/desktop`](crates/shell/src/ui/desktop) what stays on screen, and [`ui/dialogs`](crates/shell/src/ui/dialogs) one file for each dialog.

The shell runs on one GTK main loop. Hyprland’s event socket, D-Bus signals, PipeWire and PulseAudio wake it. Only the brightness of external monitors is read on a timer, once a minute, because their own buttons send no event. Each service publishes a `State` that replays its last reading to new subscribers, so a dialog opens with what is already known. A reading is unknown until the service answers, then ready, unavailable or failed.

[`bus`](crates/services/src/bus) is the one place that talks to other D-Bus services. A service declares the properties and methods it uses, with their types, and its `read` function turns them into a reading. That runs again when something it read has changed. A missing or mistyped property is a failure, never “off”. The `services` check compares every declaration with the interface files of the packaged services, except for BlueZ, which has none.

[Network](crates/services/src/network) controls go through the `Manager` trait, which NetworkManager implements. Another program, such as iwd, needs an implementation of its own there and nothing in the dialogs. Without a manager, the top bar shows what the kernel knows.

The shell reads its settings and [environment](crates/shell/src/environment.rs) once, before it draws anything, and checks them. A mistake there stops it, and Hyprland shows the reason. Code that needs a folder or a variable takes it from `Environment`, and Clippy rejects any other read. While the session runs, it only follows files that should apply at once: your wallpaper file, Codex’s account and the branches of worktrees.

[Session](crates/shell/src/session/mod.rs) owns the catalogue and keeps one named Hyprland workspace per task. It reads the compositor again after an event, then publishes a `View` that the sidebar and bars draw. Shortcuts that depend on the focused workspace wait for that read. If the shell crashes, it starts again and picks up the open windows. If it can’t start at all, the shortcut for the session menu logs out.

GTK draws with the GPU. Without one it would emulate one in memory, so the shell uses GTK’s Cairo renderer there, which needs about a quarter of the memory and opens dialogs as fast. Set `GSK_RENDERER` to choose another.

The [plugin](plugin/src) keeps a tree of splits, tabs and stacks for each workspace and does every change to it in one step, so a command from a controller can’t leave a layout half done. Hyprland only loads a plugin built for its exact version. The NixOS module builds it for `programs.hyprland.package`.

## Development

```sh
nix develop
cd atowm
cargo clippy --workspace --all-targets
cargo test --workspace
```

Inside a Hyprland session without another shell, run `cargo run`. `ATOWM_LOG=debug` prints more to stderr as JSON Lines. `ATOWM_THEME_PATH` adds folders of themes, ahead of the installed ones:

```sh
ATOWM_THEME_PATH=$(nix build --no-link --print-out-paths .#prophecy-theme)/share/atowm/themes cargo run
```

The `prophecy` check runs the theme tests on that package.

`nix build` builds the package, runs the tests and builds the plugin. The `session` check verifies the generated Hyprland configuration and compares the bundled shortcuts with the [catalogue](nix/keybindings.nix).
