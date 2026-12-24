# Desktop

In dialogs, **Tab** and **Shift+Tab** cycle forward and backward through available controls, including those in the title bar. Press **Enter** or **Space** to activate a focused button. **Esc** goes back one page or closes the dialog. Holding down an action key won’t activate a second button or skip the next page.

In a search dialog, typing from a button continues your query at the cursor. In Clipboard and Notifications, holding **Delete** while editing stops at the end of the query. Press it again to remove the selected item.

Use **↑ ↓** to move one row or **Page Up / Page Down** to move one screenful. **Home** and **End** jump to the first and last rows. In a search field containing text, they move the cursor. On a slider, they set the minimum and maximum. The keypad works the same way with Num Lock off. Scroll to browse without changing the selection.

Hold **Shift**, **Ctrl**, **Ctrl+Shift** or **Alt** to see shortcuts that use those keys in the current dialog. Release them to restore the ordinary hints.

The shortcuts in this guide are defaults. [Change or disable them in NixOS](keybindings.md).

## Workspaces

You start in a Home workspace with no windows open. Press **Super+Return** to open a terminal in your home directory. **Super+Shift+N** or **Super+N** followed by **Enter** creates another Home workspace. New workspaces start empty unless you choose a [preset](controllers.md#workspace-presets). Press **Shift+Enter** in the project picker to skip a preset once.

Home and project workspaces stay in the sidebar after you close their last window and across logins. Switching to an empty workspace leaves it empty. Restoring a workspace from History runs its saved command.

At login, atowm reuses an available, awake Home workspace or creates one if needed. You can rename, pin, snooze or close it like any other workspace.

For a [remote workspace](remote.md), press **Super+N** and enter `ssh://user@host/path`, or choose a host from `programs.atowm.sshHosts`. The terminal, tab and split shortcuts open [local Kitty with SSH](remote.md#open-a-terminal-over-ssh). On a disconnect, press **Enter** to reconnect, **A** to keep trying or **Q** to close. With zmx, reconnecting resumes the same shell. Closing Kitty asks the server to end that session, even if the request has to wait for SSH to return. Local SSH frontends work with any SSH host. Installing the optional Linux helper adds the remote computer’s applications.

For a local project, press **Super+N** and type a name, abbreviation or directory path. Relative paths start at Home. Highlight a result with **↑ ↓**. Press **Ctrl+Enter** to open the current checkout with the defaults, or **Enter** to review the options first. Choose **None** under **Preset** to start empty. Creating the workspace saves the project for next time, unless it is on an SSH host outside `programs.atowm.sshHosts`. Press **Delete** to [remove a saved project](#saved-history-and-projects) from the list.

You can also choose **Browse** to find a folder in the Workspace dialog. **Select** opens the project options. **Esc** returns to your search and keeps the query.

Leave the name blank to use the preset name or **Workspace**. Additional unnamed workspaces in the same project get a number, such as **Workspace 2**. A new workspace starts idle in **Active**. Run `atowmctl lock` in a terminal to [claim control](controllers.md), then use `atowmctl title -- "Fare checks"` to rename the workspace or `atowmctl working` to start its timer.

| Checkout | What opens |
| --- | --- |
| Current checkout | The selected directory, with its current branch and local changes |
| Existing worktree | A linked checkout reported by Git |
| New worktree | A new branch named `atowm/<task-id>` based on the selected ref |

New worktrees live in `~/.atowm/worktrees/<task-id>`. Existing worktrees stay in place. Plain directories skip Git settings.

For **New worktree**, focus **Base branch** and start typing any part of a name, or press **Enter** to browse. The dropdown has a search field and a checkmark beside the saved base. Use **↑ ↓** or **Page Up** and **Page Down** to move the highlight. Scrolling the highlight out of view pauses selection. Scroll back or use an arrow key to highlight a visible branch.

- **Local** starts from the branch on this computer and works offline.
- **Remote** fetches the latest commit when you create the worktree. If the branch was deleted or Git can’t reach it, a notification explains the failure and creation stops.

Press **F5** to refresh remote branch names. If the project has several remotes, choose one beside the search field first. You can keep searching while Git responds. If the highlighted branch disappears, the search text stays in place. Choose another result to continue.

**Enter** selects the highlighted branch and restores the checkout preview. Click **Create** to create the workspace directly from the highlighted branch. **Esc** keeps the previous base and cancels any refresh. **Alt+↓** and **Alt+↑** open and close the list. **Tab** and **Shift+Tab** move between fields without accepting a highlighted branch.

Hold **Ctrl** to see the shortcut for creating directly. **Ctrl+Enter** uses the highlighted result while the list is open and the saved settings elsewhere. **Enter** in the name field also creates the workspace. From the form, click **Back** in the title bar or press **Esc** to return to your project search.

While Create runs, the form locks and keeps the checkout preview visible. The dialog closes once the workspace is saved. If creation fails, a notification explains the problem and the form stays open. A network or sign-in failure keeps the selected branch for another attempt. A deleted branch requires a new choice. If Git already created a checkout, the form selects it under **Existing worktree**. Check any setup errors before continuing. Retrying opens that checkout without running the checkout hook again.

The controller can [capture, type and click in background windows](controllers.md#background-control) directly. To change controllers, close the owning terminal or run `atowmctl unlock` there, then run `atowmctl lock` in another terminal in the workspace.

## Take Action

Set `programs.atowm.takeAction.enable = true;` in NixOS, rebuild and restart the session. The base desktop leaves Take Action off. The [workstation](workstation.md) enables it by default. Set the option to `false` to remove the shortcut, its help entry and the Codex runtime from atowm. This leaves independently installed Codex tools alone.

Press **Super+Shift+A** in any workspace. The desktop tracks Codex sign-in in the background. If you’re signed out, the editor stays closed and a notification shows the login command. On a packaged desktop, run `atowm-action-codex login`, setting `CODEX_HOME` as shown if needed. Press the shortcut again after signing in. If a keyring change goes unnoticed, choose **Recheck** in the notification inbox.

**Target** starts on the current workspace’s computer and folder. Choose **This computer**, one of your [SSH hosts](remote.md#take-action-over-ssh) or **Other Host…** to enter an address. Switching targets keeps your draft and checks the new destination before enabling **Start**.

Describe a task in the editor. Try “In atowm, fix the flaky sidebar test in a new worktree from main.” Use **Shift+Enter** for another line.

If you lose access while editing, your draft and the last verified destination stay visible. Suggestions pause and **Start** and **Enter** stay disabled, including for `/here`. Hover over **Start** for details. If sign-in expires during submission or the terminal’s first turn, a notification tells you to sign in again. After a failed submission, **F5** can recheck local sign-in. Press **Start** to submit again.

Once Codex is available, Take Action sends the draft and current path to the autocomplete model through a private Codex app-server on your computer after a short pause. This happens **before you press Enter**, including when you sign back in with a draft open. **Target** shows the folder and checkout that Enter will use. **Tab** accepts a suggested continuation. Unaccepted text stays out of the request.

Type `$` for skills enabled in the folder shown below the editor, or start with `/` for commands. While the list is open, use **↑ ↓** to select a match and **Enter** or **Tab** to insert it. **Esc** hides the list, then closes the dialog. If the destination changes and a selected skill is missing or points to a different file, Take Action asks you to choose again.

| Command | Effect |
| --- | --- |
| `/here` | Use the current folder and checkout without calling the preview model |
| `/worktree` | Create a fresh worktree from the requested branch or the current branch |
| `/review` | Ask Codex to review uncommitted changes without editing |
| `/plan` | Ask Codex for a plan without changing files |

Take Action checks project names against saved projects and nearby directories. If a name doesn’t match, **Target** keeps the last verified folder or falls back to the current workspace. For ambiguous names, enter a full path. You can’t combine `/worktree` with `/here` or `/review`.

For a new worktree, name a local branch or a known remote branch such as `origin/main`. **New worktree from main** uses the local branch. **New worktree from latest origin/main** fetches that branch on submission. Previews only read Git data already on the target. If names overlap, use a full ref such as `refs/remotes/origin/main`. The selected commit must contain the requested subfolder.

Check **Target**, then press **Enter** or click **Start**. If it shows no destination, pressing **Start** explains why. If a pending check changes the destination, review the new details and press **Enter** again to confirm. No checkout is created during preview. The form stays in place with its controls disabled while the workspace is created.

Each dialog uses one Codex chat, which it creates on the first **Start**. The request waits in that chat until the workspace’s terminal opens it. If anything fails before then, the dialog stays open. The next **Start** takes the unanswered request back and leaves the new one in the same chat. If a worktree was created, **Target** shows its saved path and the retry uses that checkout without another fetch. Closing the dialog deletes a chat that never started. If the display disconnects during creation, atowm finishes the accepted request or reports the error.

Atowm never changes a chat that holds anything but its own unanswered request. If another Codex client opens or writes to it, the form locks and a notification says so. You can still copy the draft. Open Take Action again to use a new chat.

The new workspace appears in the sidebar while you stay where you are, and Codex starts the request in its terminal UI. If Codex asks you to trust a checkout or sign in, open that workspace to answer. History resumes the conversation without resubmitting the request.

### Codex and autocomplete settings

Take Action uses a pinned Codex CLI under a separate command name, so enabling it leaves your terminal’s `codex` command alone. The optional launcher and its daemon have their own switch, `programs.atowm.codex.enable`.

These NixOS defaults control suggestions and location inference. Choose a model available to your account and a reasoning effort it supports. Increase `debounceMs` to send fewer drafts. The confidence threshold filters only the suggested continuation.

```nix
programs.atowm.autocomplete = {
  model = "gpt-6-luna";
  reasoningEffort = "low";
  debounceMs = 420;
  minConfidence = 0.85;
  timeoutSeconds = 25;
};
```

Previews and tasks inherit your usual Codex home by default. If you configure different homes, both must be ready. Providers that don’t require OpenAI authentication can run without a Codex login. **Configured MCP servers can start and their tools can run during previews.** For a separate preview configuration, set `programs.atowm.autocomplete.codexHome` to an absolute directory with its own credentials and no unwanted integrations. Check project and system settings as well.

Set `programs.atowm.takeAction.codexHome` separately for skill discovery, staging, the terminal and History. Set `programs.atowm.takeAction.profile` to pass a named CLI profile to the terminal and History. Staging uses the app-server’s permissions for that folder. Check `/permissions` in the terminal if the resumed session is read-only.

## Launch applications

Press **Super+D** to browse installed applications on the focused monitor. Search by name, keyword, description or executable. Use **↑ ↓** to select and **Enter** to launch, or click a result. **Esc** or a second **Super+D** closes the launcher. To [recover a remote window](remote.md#recover-a-running-app) after a viewer crash, press **Super+Shift+R** or choose **⋯ → Recover remote windows…** in the remote workspace’s sidebar menu.

The list comes from visible `.desktop` entries. To add a personal launcher, put its file in `~/.local/share/applications/`. Use **Super+Return** for commands without a desktop entry.

atowm runs the entry’s `Exec` command in the workspace directory unless the entry specifies a different `Path`. Entries with `Terminal=true` open in Kitty. Apps activated only through D-Bus or an existing process may use their own working directory.

## System controls

Press **Super+C** on the focused monitor or click the sliders beside the bell on any monitor. **Tab** and **Shift+Tab** move between available controls. Press **Space** to toggle or **← →** to adjust a slider. **Super+C**, the close button or an outside click closes the panel.

The shell tracks devices and power modes from login, even while the panel is closed. All monitors share the latest readings and pending changes. Opening a panel or a device list uses those readings immediately.

Wi-Fi, Bluetooth and Mobile Data stay hidden when the service confirms there’s no matching adapter. A dimmed tile shows when the shell is still checking, the service is unavailable, or a hardware switch or networking setting blocks the radio. A highlighted tile means the radio is on. Wi-Fi shows the current network name or “Not Connected”. Bluetooth shows the connected device name or a count when several are connected. Mobile Data shows the carrier and network generation when available, or “Not Connected” for an idle modem. Hover over a shortened name to read it in full.

The icon pulses while a change is pending, with a steady highlight when motion is reduced. **Do Not Disturb** pauses previews for this session. Non-transient messages still reach the inbox. Errors from atowm remain visible.

When there’s a choice, click the name beside a slider to see the devices. The checkmark on the left and the highlighted row show the current target. Press **Esc** to go back, then **Esc** again to close.

Changes appear immediately. If a device rejects a change, the control returns to the reported setting and you get a system notification, even after closing the panel.

- **Sound output** — Click a speaker icon to mute or unmute. Adjust any output independently, even before switching to it. Select its name to make it the WirePlumber default. Apps with their own output setting may keep using it.
- **Brightness** — The main slider starts on the display where you opened the panel. Adjust another display directly in the list, or select its name to use it on the main slider until you close the panel. If one display cannot be identified, only its slider is disabled. Hover over a disabled slider for the reason. Changes made with an external monitor’s own buttons can take about a minute to appear. If you unplug the selected display, choose another before using the main slider.

Wi-Fi and Mobile Data use NetworkManager. Bluetooth uses the first BlueZ adapter. The built-in display needs a matching kernel backlight. External displays require DDC/CI enabled on the monitor, the Linux `i2c-dev` module and permission to access its I²C device. atowm includes `ddcutil` and leaves system permissions unchanged. A nested desktop can affect host audio and radios. Its virtual display does not control the host backlight.

## Sidebar and monitors

The sidebar starts collapsed on the leftmost monitor. Click the button at the start of the top bar or press **Super+B** to expand or collapse it. Both controls save your choice. When it’s collapsed, windows use the full width.

**Super+Space** opens the workspace switcher on the focused monitor. Search by title, project, branch or status. Results update if a linked worktree changes branch while you search. See [Several monitors](#several-monitors) for which one a workspace opens on.

**Active** starts open. Pinned tasks appear above it. Working and snoozed tasks appear near the bottom. Folding a section keeps every on-screen workspace visible, with a mark for each monitor. A still ring marks ongoing work. The timer shows seconds for the first minute, then whole minutes, then hours and minutes. An amber mark means an app needs input.

**Working** and **Snoozed** each show up to three rows when expanded. Scroll within either section to see the rest. On-screen workspaces count toward the limit. Short displays can show fewer rows. **Pinned** and **Active** use the available space.

Hold **Super** to see workspace numbers and, when space permits, the shortcuts for Workspace, Terminal, Apps and Help. Shortcuts remapped to other modifiers stay in the expanded sidebar. If you disable `guideHold`, all four hints stay there.

Set `showToggleButton` to `false` to hide the button in both states. Set `showShortcutHints` to `false` to hide the hints in both the sidebar and the guide. The sidebar and keyboard help shortcuts (**Super+B** and **Super+/** by default) still work if assigned.

This NixOS example hides the button, keeps the hints and raises the row limit to five. Use a positive integer for the limit. Restart the session after rebuilding.

```nix
programs.atowm.sidebar = {
  maxDockedRows = 5;
  showToggleButton = false;
  showShortcutHints = true;
};
```

`atowm-shell --config` takes the same settings in JSON. An unknown setting or a value of the wrong type stops the session, and Hyprland shows which one it is.

```json
{
  "sidebar": {
    "maxDockedRows": 5,
    "showToggleButton": false,
    "showShortcutHints": true
  }
}
```

Hover a row and open **⋯** to pin, dismiss attention, snooze, wake or close a workspace. The button stays highlighted while the menu is open, even when you're managing a different workspace.

Snoozing leaves processes running. Snoozing the focused workspace returns you to the last workspace you visited this session that is still open and awake. If there is none, you land in a new, empty Home workspace. Snoozing a background workspace leaves focus alone. Selecting a snoozed workspace or receiving an attention request wakes it.

Each monitor shows network status. “Offline” means the check found no connection. If the check fails, the network area stays blank. A single temporary notification explains the failure unless Do Not Disturb is on. The next successful check clears it.

Red indicates screen capture, amber indicates microphone use and green indicates camera use. Microphones and cameras are read from PipeWire, so an app that opens a device directly can go unnoticed. Screen capture is read from Hyprland as well, which notices any program. A capture has to last a second, so screenshots don’t light it. Hyprland reports none while the screen is still, when only sharing through the desktop portal keeps the light on.

The 24-hour clock and laptop battery are on by default. Hover for the full date and time zone or the battery’s charge and status. Under `programs.atowm.topBar`, set `clock.enable` or `battery.enable` to `false` to hide either.

This example keeps the date and charge percentage visible. Narrow bars show them only in the tooltips.

```nix
programs.atowm.topBar = {
  clock.showDate = true;
  battery.showPercentage = true;
};
```

Click the battery or press **Super+Shift+B** to see the modes the system offers. The checkmark follows the active mode. If another app changes it, the highlight stays on the mode you were browsing as long as it’s still available. Click a mode or press **Enter** or **Space** to apply it. A failed change restores the previous checkmark and shows a temporary notification. If the service is unavailable, the picker shows a message and stays open so it can recover when the service returns.

The module enables `services.power-profiles-daemon` by default unless another power manager is configured.

Click the microphone (**Super+M**) to mute the default input or the camera (**Super+V**) to disable WirePlumber cameras. Click again to restore them. Both shortcuts work during workspace updates and cancel an unfinished guide selection. A slash shows what’s off. The glow tracks activity independently, including other inputs.

Hover over a disabled microphone or camera control to see why it’s unavailable. Using its shortcut also shows the reason in a notification. If the camera service fails, the camera control stays unavailable until the service recovers.

With per-user PipeWire, the NixOS module runs camera discovery separately for all sessions. Disabling it survives restarts and logins. Apps that open video devices directly can still use them.

## Tray icons

Apps that run in the background, such as chat, sync and VPN clients, can show an icon at the left of the top bar’s controls. New icons appear on the left, so the other controls stay in place. If the bar runs out of space, the newest icons move into the **⌄** menu.

- **Click** or **right-click** — Open the app’s menu. If it has none, a click activates the app and a right-click asks it to show its own.
- **Double-click** — Activate the app, which usually opens its window. Some apps offer only a menu.
- **Middle-click** or **scroll** — Send the app’s secondary action or a scroll step, such as changing the volume.

In the **⌄** menu, highlight an app to open its menu. Selecting an app without a menu activates it.

Press **Super+Y** to list every tray app on the focused monitor, including those with an icon in the bar. Use **↑ ↓** to browse, **→** or **Enter** to open an app’s menu, **←** to go back and **Esc** to close. Pressing the shortcut again also closes the list. It works over fullscreen windows. To change it, set [`tray`](keybindings.md#names).

After you activate an app or choose an item from its menu, its window comes to the front if the app asks for focus within three seconds. An app that needs attention can switch to a different icon. Text that an app would show beside its icon, such as a network speed, appears in the tooltip. Icons disappear when an app exits or reports that it’s idle.

Icons follow the same order as in GNOME: the app’s own icon folder, then the icon theme, then an image from the app. atowm prefers a symbolic version from the folder or theme and tints it to match the bar. Other icons keep their colors. If an app’s icon file is slow to load, the next best icon appears until it’s ready.

Apps need StatusNotifierItem support, which most toolkits include. Icons from the older X11 tray don’t appear. If another tray such as Waybar is already running, it keeps the icons until it exits. A nested desktop shares the host’s tray in the same way.

Under `programs.atowm.topBar.tray`, set `maxIcons` to limit the icons in the bar. The rest move into the **⌄** menu, and `0` moves them all. By default, the bar shows as many as fit. Set `enable = false;` to hide the icons and leave the tray to another program.

```nix
programs.atowm.topBar.tray.maxIcons = 5;
```

## Keyboard input

Click the layout code in the top bar to choose a keyboard layout. **Super+Ctrl+Space** opens the picker on the focused monitor. The checkmark shows the active layout. Use **↑ ↓** to browse, **Enter** or **Space** to switch, and **Esc** to cancel. The picker closes immediately. If the compositor rejects the change or fails to confirm it, a notification explains what went wrong.

By default, the button appears when there are multiple layouts. Set `programs.atowm.topBar.keyboard.enable = false;` to hide it and keep **Super+Ctrl+Space** available.

To configure US English and German on NixOS, add this to your configuration, rebuild and restart the session.

```nix
programs.atowm.extraConfig = ''
  hl.config({ input = { kb_layout = "us,de" } })
'';
```

Switching changes all keyboards with multiple layouts together. They must have the same layouts in the same order. A dash means they currently disagree. Numbers distinguish variants with the same code or layouts without a known code. Hover over the button for the full name.

Letter shortcuts follow the active layout. For example, on a Russian layout the key marked **D** on a US keyboard produces **В**, so **Super+D** won’t open the launcher. Use **Super+Ctrl+Space** to switch back.

In a nested desktop, switch layouts on the host.

## Several monitors

Each monitor shows a workspace of its own. A workspace you open appears on the monitor you’re on. If another monitor already shows it, focus moves there. To move a workspace to another monitor, show something else first, then open it there.

Press **Super** with **H J K L** to move between monitors past the outermost window. Add **Shift** and use the arrow keys to take the window or selection with you, into the workspace on that monitor.

To use all monitors for one task, let each workspace extend over them. They then switch, snooze and close together, and a new monitor joins the current workspace. When you unplug one, its windows return to the first monitor.

```nix
programs.atowm.extendWorkspaces = true;
```

### Arrange and scale

New monitors extend the desktop to the right, at a scale that suits them. Each can have its own, including fractional ones. Run `hyprctl monitors` for connector names and try a scale live.

```sh
hyprctl eval "hl.monitor({ output = 'eDP-1', mode = 'preferred', position = 'auto', scale = 1.5 })"
```

To keep it across logins, add the monitors to your NixOS configuration.

```nix
programs.atowm.extraConfig = ''
  hl.monitor({ output = "eDP-1", mode = "preferred", position = "auto", scale = 1.5 })
  hl.monitor({ output = "DP-1", mode = "preferred", position = "auto-left", scale = 1.25 })
  hl.monitor({ output = "HDMI-A-1", mirror = "eDP-1" })
'';
```

`mirror` repeats another monitor instead of extending the desktop. Positions use logical pixels, so a 3840×2160 display at 1.5 is 2560 wide. The desktop and GTK 4 apps draw at the exact scale.

## Wallpaper

Without a wallpaper, each theme has its own desktop. `adwaita` is plain and `prophecy` tiles a perforated mesh.

For a personal setting, write one line per display in `~/.config/atowm/wallpaper.conf` (under `$XDG_CONFIG_HOME` if set). It applies when you save the file. Nested sessions use it too.

```
output * bg ~/Pictures/coast.jpg fill
output eDP-1 bg ~/Pictures/coast.jpg fit
output DP-2 bg #152234 solid_color
```

`fill` covers the display and crops the edges if needed. `fit` keeps the entire image visible. Both preserve its proportions. The other modes are `stretch`, `center` and `tile`. Run `hyprctl monitors` for the names of your displays.

For a NixOS default, configure the image and any per-monitor overrides, rebuild and start a new session.

```nix
programs.atowm.wallpaper = {
  image = ./coast.jpg;
  mode = "fill";
  outputs."eDP-1".mode = "fit";
  outputs."DP-2" = {
    image = null;
    color = "#152234";
  };
};
```

A Nix path copies the image into the store. Use an absolute string such as `"/home/alice/Pictures/coast.jpg"` to load the file at runtime instead. With no explicit mode, images use `fill`. Set `image = null;` for a solid background. The optional `color` also fills uncovered areas and replaces missing files. It defaults to the theme’s own color. `image = "theme";` is the theme’s desktop.

Connector names and monitor descriptions both work as output names and inherit any omitted settings. The NixOS defaults come first, then the personal file.

## Skydive

Enable the optional [Waterfall integration](../skydive/README.md) alongside `programs.atowm.enable`.

```nix
programs.atowm.waterfall.enable = true;
```

The session starts one background provider. Press **Super+Shift+,** or run `waterfall-preferences` to choose an account, microphone and monitor. Sharing is off by default. Starting a session lets Skydive see and control the desktop. The start command can grant access immediately, without a portal dialog.

### Monitors and workspaces

Skydive sees one monitor in full, with a thumbnail of each other monitor beside it. It starts on the monitor you are using and opens another by clicking its thumbnail. Looking at another monitor leaves your pointer where it is. Working there moves it. To share a single monitor, set **General → Monitor** to `focused` or to an output name.

Turn on **General → Share Hidden Workspaces** to add a thumbnail for each workspace that no monitor shows. Skydive can then work in one of them while you use another. Your pointer, focus and screen stay as they are, so follow along by switching to the workspace. Input to an app fails while you are in that same app.

In a hidden workspace, Skydive can click, drag, scroll and type in windows and choose tabs. It can’t open menus or the app launcher, use **Super** shortcuts, hold a button or draw. Typed characters must be on your keyboard layout. Replies appear on the monitor that Skydive last looked at.

`programs.atowm.waterfall.settings` sets defaults for everyone on the computer, with the names from Waterfall’s `config.toml`. Changes in Preferences take effect when you reconnect.

```nix
programs.atowm.waterfall.settings = {
  monitors = "all";
  hidden_workspaces = true;
};
```

### Start and stop

Click **Login** for browser or device-code sign-in, **Idle** or **Listening** to start sharing, and **Skydiving** to stop. The button is disabled while connecting or stopping.

The module installs a GTK 4 stylesheet at `/etc/xdg/waterfall/style.css`. The command editor uses the desktop palette for its background, text, focus ring, caret, selection and scrollbar. Preferences keep their own light or dark appearance. High contrast takes precedence.

Change or disable the global prompt shortcut in **General → Command Editor**. **Ctrl+L** still works inside Waterfall.

| Shortcut | Command | Action |
| --- | --- | --- |
| Super+Shift+G | `waterfall toggle` | Start or stop sharing |
| Super+Shift+X | `waterfall force-stop` | Stop immediately and revoke RPC control |
| Super+Shift+K (default) | `waterfall command` | Open the prompt while sharing |
| Super+Shift+M | `waterfall mic toggle` | Toggle the session microphone |
| Super+Shift+, | `waterfall-preferences` | Open preferences |

The Default profile checks local Codex credentials every 15 seconds, even while signed out. If needed, it also checks the Codex app server at startup and once a minute while signed out. Use **Account → Recheck Authentication** or `waterfall recheck-auth` to check both immediately. An API key alone won’t work. Named profiles use Waterfall sign-in.

An external login never starts sharing. Logout or an account switch stops sharing. After a Waterfall sign-out or rejected login, sign in again in Waterfall to resume checks.

A crossed microphone beside **Skydiving** means the session is muted. Session controls leave system mute and future sessions unchanged.

Wait for `waterfall status` to report `sharing` before sending work. See the [CLI contract](../skydive/README.md#cli-contract) for commands, output and errors.

Set **Editor Position** in **General → Command Editor**. The prompt defaults to the bottom right of the focused monitor, clears the sidebar and bar, and stays above fullscreen apps.

`waterfall rpc` speaks JSON-RPC over standard input and output. Observation, screenshots and control each require an explicit grant in **Preferences → Agent**. See the [RPC contract](../skydive/schemas/control-v1.json).

## Window controls

Press **Super+/** for keyboard shortcuts, including enabled integrations. Use **Home** or **End** to jump to either end and **Esc** to close.

Hold **Super** for 300 ms to reveal numbered workspaces, even with the sidebar hidden. Press **↑/↓** to browse. You can start moving immediately with **Super+↑/↓**. Release **Super** to switch, or press **Esc** while holding it to cancel. A hold without movement leaves the current workspace alone.

The guide dims each window from border to border, including its title bar. App icons stay centered over the window contents. Windows stop taking input until the guide closes. The top bar shows the highlighted workspace’s status, name, project and linked worktree branch on the left. Its number replaces the clock and indicators on the right.

**Super+G**, **Super+P** and **Super+Backtick** open the workspace, pane and tab guides immediately. Keep **Super** down to browse. **1–9** selects a target and **0** moves to the next page. Outside the guide, **Super+1–9** goes straight to a workspace on the first page.

| Shortcut | Action |
| --- | --- |
| Super+Return / Super+D | Open a terminal or the app launcher |
| Super+Shift+A | Take Action with Codex (when enabled) |
| Super+R / Super+Shift+R | Open workspace history or recover remote windows |
| `Super+\` / Super+− / Super+T | Add a terminal beside, below or in a tab |
| Super+← / → or Super+[ / ] | Previous or next tab |
| Super+W / Super+S / Super+E | Tabbed, stacked or split layout |
| Super+H / J / K / L | Focus left, down, up or right |
| Super+Shift+Arrow / Super+Ctrl+Arrow | Move or resize a window |
| Super+A / Super+Z | Focus the parent or child container |
| Super+Shift+Space / Super+F | Toggle floating or fullscreen |
| Super+Q | Close the focused window |
| Super+Tab | Return to the previous open, awake workspace |
| Super+/ | Show keyboard help |
| Super+Shift+E | Open Power and Session |

Right-click a title bar to add a terminal tab. Scroll over the strip to switch tabs. Middle-click a tab to close its window. See the [shortcut catalogue](../atowm/nix/keybindings.nix) for the complete list of defaults.

## Power and session

On the installed desktop, use the [`session` shortcut](keybindings.md) (default **Super+Shift+E**). Use **↑ ↓** to select an action. When several actions are available, hold **Alt** to see their numbers. Select by number with or without **Alt**, including on the numeric keypad. Release **Alt** and press **Enter** to choose, or click a row. If the selected action disappears, select again before pressing **Enter**.

**Suspend** puts the computer to sleep immediately. **Log Out**, **Restart** and **Power Off** ask for confirmation. Press **Esc** to go back or close the menu. Logging out ends only this session.

Only available actions appear. For actions marked **Authentication required**, polkit prompts for credentials after the menu closes. Cancelling the prompt leaves the session running.

The atowm NixOS module starts a graphical polkit agent with the session for all desktop applications. If you already run an agent, set `programs.atowm.polkitAgent.enable = false;` to disable the bundled one.

In the [nested desktop](../nested/README.md), **Super+Shift+E** still exits the nested window.

## Close and reopen

**Super+Shift+Q** asks for confirmation before closing the workspace. **Cancel** starts focused. Press **Tab** or **→** and then **Enter** to confirm. If this is the last workspace, atowm asks you to create another first. Closing a visible workspace on another monitor keeps focus where it is and leaves a Home workspace on that monitor.

If a window remains open, finish saving and try again. Branches and worktrees stay on disk.

**Super+R** opens history. Search by title, project, branch or path, check the command and press **Enter**. The command runs locally in a fresh workspace. [SSH launches](remote.md#resume-from-history) use `on-remote` to run a program on the host.

Only the controller or its [resume hook](controllers.md#resume-a-session) can save an entry with `atowm remember` or `atowmctl remember`. Closing a workspace leaves history unchanged. Other windows and layouts last only for the session.

### Saved history and projects

atowm keeps the newest launches and projects. These are the NixOS defaults. Entries over a limit are dropped the next time atowm saves.

```nix
programs.atowm = {
  history.limit = 200;
  projects.limit = 100; # folders and SSH addresses
};
```

Press **Delete** in history or the project picker to remove the selected entry. In search, it first edits selected text or text after the cursor. This only forgets the entry. Folders, worktrees and open workspaces stay as they are. Home, a typed address and the hosts in `programs.atowm.sshHosts` cannot be removed.

Projects, tasks and history live in `$XDG_STATE_HOME/atowm/tasks.json`. The default state directory is `~/.local/state`. If atowm cannot read the file, it leaves it untouched and shows an error that names it. Log out with **Super+Shift+E** and move the file away to start with an empty list.

## Clipboard history

Clipboard history is off by default. Enable it and start a new session. The other values are the defaults.

```nix
programs.atowm.clipboard = {
  enable = true;
  images = true;
  limit = 50;
  minutes = 60;
  maxBytes = 32 * 1024 * 1024;
};
```

Press **Super+Shift+V**. Search for copied text, or for `image`, `link` or `code`. The selected entry opens in place, as does one that you point at or scroll to. **Enter** or a click on the open entry copies the original contents again and closes the dialog, ready to paste.

| Key | Action |
| --- | --- |
| Tab / Shift+Tab | Cycle through search, the entry’s buttons and **Clear All** |
| Delete | Remove the selected entry. In search, it first edits selected text or text after the cursor |
| Ctrl+Shift+P | Pause or resume recording, like the switch in the title bar |

**Clear All** asks before it empties the history. History stays in memory, is shared across workspaces and ends with the session. Copying the same content again moves it to the top. Removing entries leaves the current clipboard untouched.

Only the regular clipboard is recorded, never the primary selection. Offers that a password manager marks as sensitive are skipped. **Some apps copy secrets without marking them**, so pause history first.

Text entries hold up to 256 KiB of UTF-8 and restore byte for byte. Images must be PNG or JPEG, up to 8 MiB and 32 megapixels. Set `images = false;` to record text only.

## Notifications

Switching workspaces keeps previews and their timers running. A dialog or keyboard guide hides the stack and pauses its timers. When it closes, existing previews resume with their remaining time and new arrivals get their full duration. Messages you read in the inbox, dismiss or acknowledge stay out of the stack.

Previews appear in the order they arrive. When more arrive than `visible` allows, the edges of their cards look out below the last one, and move up as earlier ones expire. Scroll or click the edges to browse in either direction. Each timer only runs while its preview is on screen. Hover to pause them. With reduced motion enabled, previews show the full text immediately and skip the moving countdown. They expire on the same schedule.

**Super+Esc** or a right-click hides all previews and **Super+I** opens the notification inbox. Search or use **↑ ↓** to select a message. As in the clipboard history, it opens in place.

Press **Enter** to run the default action. **Tab** and **Shift+Tab** cycle through search, the message’s actions, its dismiss button and **Clear All**. The focused action scrolls into view. Press **Enter** to activate it, or use **Delete** to dismiss the selected message. An action closes its message, unless the app asked to keep it open (`resident`). In the search field, **Delete** edits the query when text is selected or follows the cursor.

The inbox keeps messages in memory until dismissal, withdrawal, eviction or logout. Transient messages skip history. If another service owns desktop notifications, atowm still shows workspace requests and errors. An error from the active dialog appears immediately while other previews stay paused.

These are the NixOS defaults. An app can override the preview timeout.

```nix
programs.atowm.notifications = {
  visible = 2;
  limit = 100;
  timeout = 7; # seconds of visible time
};
```

## Color system

Nix builds the [OKLCH palette](../common/src/atowm_common/colors.py) once for the desktop, nested window, greeter, boot splash, GTK 4, Kitty and Nushell. Run `nix build .#palette` to inspect the generated JSON in `result`.

Each color family uses the same tone numbers, which are OKLCH lightness percentages. `MATERIALS` maps steel, enamel and glass finishes to families and tones. Other roles describe purpose, so `selection` and `primary` can evolve independently even when they share a swatch.

The `prophecy` theme gets the palette as [CSS variables](../atowm/README.md#themes). `adwaita` uses libadwaita’s own colors.

Choose a role by what the element communicates. Keep gradient stops, opacity and transitions in the component.

| Use | Roles |
| --- | --- |
| Neutral backgrounds and warm panels | `canvas` or `surface`, with `Inset`, `Raised` and `High` variants |
| Metal surfaces | Use `steel` for gray panels, `steelText` for primary labels and `steelSecondary` for supporting text and icons. Use `enamel` for red plates and `glass` for cyan surfaces. |
| Search and cyan surfaces | `textHint` for placeholders, `glassText` for search icons, body text and secondary actions, and `glassHighlight` for headings, default actions and interaction feedback |
| Interaction | `surfaceHover`, `surfacePressed`, `selection`, `selectionMuted` and keyboard `focus` |
| Text | `textStrong`, `text`, `textSecondary`, `textMuted` or `textSubtle`. Reserve `textOnFill` and `textOnFillMuted` for warm red fills |
| Outlines | `divider`, `borderSubtle`, `border`, `borderStrong`, `borderActive`, `borderEmphasis` and `borderHover` |
| Status | `info`, `success`, `warning` and `danger` for text. Use their `signal` variants for lamps and progress indicators |
| Decoration | `primary` and `accent` shades for bevels and highlights, `shadow` for depth, `scrim` for dimming |

A warning label uses `var(--warning)` in the desktop’s CSS, `Theme.colors.warning` in QML and `$warning` in a native template. Add a new role in `_ui` only when its purpose is distinct. Check foreground and background combinations in the [contrast tests](../common/tests/test_colors.py).

### GTK 4 and libadwaita

Run `nix build .#gtk4-theme` to generate `result/share/atowm/gtk4.css`. Load it as application CSS to use the palette with libadwaita widgets. The [derivation](../gtk4-theme/package.nix) defaults to `:root` and accepts a CSS selector for a single surface. [Waterfall](../skydive/module.nix) uses `window.command` and adds its own editor rules. The module keeps GTK settings for other applications intact.

## Kitty and Nushell

Build the terminal themes separately with `nix build .#kitty-theme` or `nix build .#nushell-theme`. The combined `nix build .#theme` puts both configurations, the GTK 4 stylesheet and the `prophecy` theme under `result/share/`.

### Kitty

The WM enables the Kitty theme by default. Set `programs.atowm.kitty.enable = false;` to keep Kitty and skip the system theme. For an existing Kitty installation without the WM, import `atowm.nixosModules.kitty` and set `programs.atowm.kitty.enable = true;`.

Kitty reads `/etc/xdg/kitty/kitty.conf` before `~/.config/kitty/kitty.conf`. Put personal overrides in the latter.

### Nushell

Set `programs.atowm.nushell.enable = true;` to install the themed shell and make it the default at your next login. Accounts with explicit shells keep them. Root keeps Bash by default. The default shell also applies to remote commands.

To use the theme without changing login shells or installing the WM, import `atowm.nixosModules.nushell` and set these options.

```nix
programs.atowm.nushell = {
  enable = true;
  setDefaultShell = false;
};
```

Put personal overrides in `~/.config/nushell/autoload/`.
