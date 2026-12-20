# Desktop

## Workspaces

Open **Workspace** with **Super+N**. Press **Enter** on Home for a temporary desktop. It disappears when its last window closes and has no history entry.

For a project, type a name, abbreviation or directory path. Relative paths start at Home. Select a result with **↑ ↓** and **Enter**. A successful launch registers the directory.

| Checkout | What opens |
| --- | --- |
| Current checkout | The selected directory, with its current branch and local changes |
| Existing worktree | A linked checkout reported by Git |
| New worktree | A new branch named `atowm/<task-id>` based on the selected ref |

New worktrees live under `$XDG_STATE_HOME/atowm/worktrees/`. atowm uses local Git information without fetching. Plain directories skip Git settings.

Use **Tab** to move between fields, **↑ ↓** to change a selection and **Space** to toggle an independent display. **Ctrl+Enter** launches from any field. **Esc** returns to the search results.

## Sidebar and monitors

The sidebar stays on the leftmost monitor. **Super+B** collapses it to a narrow strip. **Super+J** opens the workspace switcher on the focused monitor. Search by title, project, branch or status. Selecting a visible workspace moves focus to its monitor.

**Active** starts open. Pinned tasks appear above it. Working and snoozed tasks appear near the bottom. Folding a section keeps every on-screen workspace visible, with a colored stripe for each monitor. The spinner shows elapsed work time. An amber mark means the controller needs input.

Hover a row and open **⋯** to pin, snooze, wake or close a workspace. Snoozing leaves processes running. An attention request wakes the workspace.

Each monitor has its own clock, network status and capture indicators. Red indicates screen capture, amber indicates microphone use and green indicates camera use. Detection uses PipeWire plus checks for `wf-recorder` and `wl-screenrec`. Apps that bypass these sources may go undetected.

## Window controls

Hold **Super+G**, **Super+P** or **Super+Backtick** to number workspaces, visible panes or tabs. **1–9** selects a target and **0** moves to the next page. The arrows move the highlight. **Enter** confirms and releasing **Super** cancels. **Super+1–9** goes straight to a workspace on the first page.

| Shortcut | Action |
| --- | --- |
| Super+Return / Super+D | Open a terminal or the app launcher |
| Super+H / Super+V / Super+T | Add a terminal beside, below or in a tab |
| Super+[ / Super+] | Previous or next tab |
| Super+W / Super+S / Super+E | Tabbed, stacked or split layout |
| Super+Arrow | Focus a window |
| Super+Shift+Arrow / Super+Ctrl+Arrow | Move or resize a window |
| Super+A / Super+Z | Focus the parent or child container |
| Super+Space / Super+F | Toggle floating or fullscreen |
| Super+Q | Close the focused window |
| Super+Tab | Return to the previous Sway workspace |
| Super+/ | Show keyboard help |
| Super+Shift+E | Confirm session exit |

Right-click a title bar to add a terminal tab. Scroll over the strip to switch tabs. Middle-click a tab to close its window. See the [Sway configuration](../python/config/sway.conf) for the complete bindings.

## Close and reopen

**Super+Shift+Q** asks for confirmation before closing the workspace. Save work in independent displays first. Closing shuts those displays down. If a native window remains open, finish saving and try again. Branches and worktrees stay on disk.

**Super+R** opens history. Search by title, project, branch or path, check the saved command and press **Enter**. This creates a fresh workspace and starts its controller in the recorded directory. Other windows and layouts last only for the session. A [resume hook](controllers.md#resume-a-session) can restore a specific editor or agent session.

Projects, tasks and history live in `$XDG_STATE_HOME/atowm/tasks.json`. The default state directory is `~/.local/state`.

## Notifications

Hover to pause the preview timers. Scroll to browse the stack. **Super+Esc** hides previews and **Super+I** opens the inbox. Search or use **↑ ↓** to select a message, **Tab** to choose an action and **Enter** to run it. **Delete** dismisses the message.

The inbox keeps messages in memory until dismissal, withdrawal, eviction or logout. Transient messages skip history. If another service owns desktop notifications, atowm shows only workspace requests.

These are the NixOS defaults. An app can override the preview timeout.

```nix
programs.atowm.notifications = {
  visible = 2;
  limit = 100;
  timeout = 7; # seconds of visible time
};
```

## Nushell and Foot

Set `programs.atowm.nushell.enable = true;` with the default module, rebuild and log in again. You can also import `atowm.nixosModules.nushell` or `atowm.nixosModules.wm` separately.

Nushell becomes the default for accounts using the system shell, including remote commands. Root keeps Bash by default. Set an explicit shell for accounts that require POSIX syntax over SSH.

The [palette generator](../python/src/atowm/theme/palette.py) adjusts OKLCH chroma to fit sRGB while preserving hue and lightness. Run `nix build .#theme` to inspect the generated files in `result/share/`.

Put Nushell overrides in `~/.config/nushell/autoload/`. If you have a personal `foot.ini`, add `include=/etc/xdg/foot/foot.ini` near the top to inherit the theme. Set `programs.atowm.nushell.footTheme = false;` to disable the Foot theme.
