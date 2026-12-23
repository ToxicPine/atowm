# Keyboard shortcuts

Set `programs.atowm.keybindings` in your NixOS configuration. Rebuild and
restart the session. The [desktop guide](desktop.md) describes the defaults.
Open keyboard help with **Super+/** to see your active shortcuts.

```nix
programs.atowm.keybindings = {
  session = "Super+Shift+P";
  launcher = [ "Super+D" "Alt+F2" ];
  controls = "Super+C";
  history = null;
  previousTab = "Super+Left";
};
```

Omit an action to keep its defaults. A string or nonempty list replaces the
whole assignment. Above, `previousTab` keeps the arrow shortcut and drops
**Super+[**. Use `null` to remove every shortcut for an action. Buttons and
other ways to invoke the action keep working. The `takeAction` binding applies
only when [Take Action](desktop.md#take-action) is enabled. To remove its
Codex dependency too, set `programs.atowm.takeAction.enable = false;`.

Help shows all alternatives in order. Tooltips, guide badges and sidebar hints
use the first. Disabled shortcuts disappear, including the entire hint panel
if none of its four actions have bindings. The [sidebar settings](desktop.md#sidebar-and-monitors)
control visibility independently. Keep a sidebar shortcut if you hide the toggle.

## Names

| Area | Action names |
| --- | --- |
| Launch | `new`, `home`, `terminal`, `launcher`, `takeAction`, `horizontal`, `vertical`, `tab` |
| Workspaces | `switch`, `back`, `previousWorkspace`, `nextWorkspace`, `closeWorkspace`, `history`, `recover` |
| Numbered guides | `guideHold`, `workspaces`, `panes`, `tabs`, `workspace1` through `workspace9`, `nextPage` |
| Focus | `previousTab`, `nextTab`, `focusParent`, `focusChild`, `focusLeft`, `focusDown`, `focusUp`, `focusRight` |
| Windows | `closeWindow`, `fullscreen`, `floating`, `tabbed`, `stacking`, `split` |
| Move and resize | `moveLeft`, `moveDown`, `moveUp`, `moveRight`, `resizeLeft`, `resizeDown`, `resizeUp`, `resizeRight` |
| Desktop | `help`, `sidebar`, `controls`, `keyboard` (keyboard input), `power` (power mode), `session`, `inbox`, `tray` (tray icons), `hideNotifications`, `microphone`, `camera`, `clipboard` |

Use one key with optional **Super**, **Alt**, **Ctrl** and **Shift** modifiers.
Letters, digits, F1–F35, punctuation, navigation keys and common media keys
are supported. The [catalogue](../atowm/keybindings.nix) lists the accepted
names and defaults. Key names ignore case. Use **Shift** explicitly.
**Mod4**, **Mod1**, **Control**, **Return**, **Escape** and **slash** are
accepted aliases. Use `"Super+backslash"` to avoid escaping a backslash in Nix.

Nix checks the effective assignments, including generated chords. Reusing
**Super+C** for the launcher conflicts with controls even if written as
`"mod4+c"`. Move or disable controls in the same change. For example, swap two
actions with `{ launcher = "Super+C"; controls = "Super+D"; }`.

## Holding Super

The compositor starts the workspace guide after 300 ms of holding **Super**
alone. Set `guideHold = null;` to disable that gesture. Releasing **Super**
still commits a selection after browsing, including a quick arrow chord.
The three immediate guides, workspace steps, numbered selections and next page
must include **Super** so they work while it is held. Arrows and Enter are
reserved as the second key of each immediate guide. For example,
`panes = "Super+U";` also moves the held pane guide's navigation to
**Super+U+Arrows** and **Super+U+Enter**.

## Nested sessions

Both [nested packages](../nested/README.md) add **Alt** alternatives to Super
chords that lack Alt. The bare hold and release work as usual. Keyboard
layouts follow the host, so the `keyboard` action is disabled.

Keyboard help groups the [host window shortcuts](../nested/keybindings.nix)
under **Nested window**. Use `nestedFullscreen` (**Super+Shift+F**) for the
whole desktop and `fullscreen` (**Super+F**) for the focused app. In Nested,
`session` (**Super+Shift+E**) exits the window.

Pass shared overrides to both packages and set `nestedFullscreen` only on
the Nested package. Nix checks for conflicts across both sets of shortcuts,
including generated Alt alternatives.

```nix
let
  keys = { launcher = "Super+O"; history = null; };
in {
  programs.atowm.keybindings = keys;
  environment.systemPackages = [
    (inputs.atowm.packages.${pkgs.stdenv.hostPlatform.system}.nested.override {
      keybindings = keys // { nestedFullscreen = "Super+F11"; };
    })
  ];
}
```

## Scope and escape hatch

The clipboard shortcut is active only with `clipboard.enable`. Waterfall
keeps its own shortcuts. Its fixed keys participate in collision checks when
enabled, and its live prompt preference yields to managed shortcuts.

Dialog navigation stays local, including Enter, Escape, arrows, Tab, row
numbers, form submission, clipboard actions and recovery choices. The greeter,
remote terminal prompts and application accelerators keep their own controls.
Title-bar clicks, the floating mouse modifier and the `atowm key` input
command are independent of global keyboard shortcuts.

Use `programs.atowm.extraSwayConfig` for custom commands, input settings or
[preset shortcuts](controllers.md#workspace-presets). It is appended last.
Raw Sway commands can override managed bindings and are outside collision
checks and generated help. The Hyprland session has
[`programs.atowm.hyprland.extraConfig`](../hyprland/README.md) for the same
purpose. Use `keybindings` for changes to listed actions.
