# atowm on a Mac

atowm runs natively on Apple silicon Macs. Sway tiles macOS applications,
Wayland applications and windows from other computers side by side. There is no
Linux virtual machine involved.

You need macOS 26 and [Nix](https://nixos.org/download) with flakes. Nothing
here needs an administrator or a change to System Integrity Protection.

| Command | What you get |
| --- | --- |
| `nix run .#nested` | atowm in a window. Other applications stay where they are. Add `-- --fullscreen` or press **Super+Shift+F** to fill the screen. |
| `nix run .#desktop` | atowm over the whole screen. It takes in every application you open. |
| `nix run .#desktop enable` | The same desktop at each login. `disable` undoes it. |

The first launch asks for **Accessibility** and **Screen Recording** under
System Settings → Privacy & Security, on behalf of **Wawona Desktop**. atowm
needs them to move and show the windows of other applications. Wayland
applications work without either. macOS asks again after an update, and about
once a month for Screen Recording. Its recording indicator stays on.

## Use macOS applications

**Super+D** lists your applications. The chosen one opens as a tile, and its
save panels and dialogs float above it. Resize, close and move it between
workspaces like any other window. Choosing an application that is already open
takes you to its window.

An application can refuse a size. A window that can't grow leaves part of its
tile empty, and one that can't shrink is cropped.

The top bar has a second row for the menus of the focused macOS application,
with their shortcuts, check marks and disabled items. It's blank while anything
else has the focus. If the menus don't fit, one button holds them all.

Copy and paste text, images and files between macOS and Wayland applications.

### Keys

The modifiers follow a PC keyboard, so **Alt** is ⌘ and **Super** is ⌥. On an
Apple keyboard, hold ⌥ for atowm's shortcuts and ⌘ for the application's.
**⌘C** copies in TextEdit and **⌥D** opens the launcher. The right ⌥ still types
symbols.

## Run it as your desktop

In `nix run .#desktop`, atowm covers the menu bar and the Dock and receives
shortcuts such as ⌘Tab. macOS keeps running underneath, because its applications
depend on it.

- **To leave**, press **Super+Shift+E**.
- **In an emergency**, press **Control+Option+Command+Escape**. It works even if
  Sway no longer responds or a system prompt has the keyboard.
- **If atowm hangs**, a separate process ends it after ten seconds.
- **If atowm crashes** after a login, it starts again. After three attempts in
  two minutes the standard desktop stays.
- **To skip it once**, hold **Option** while you log in.

Each of these brings the menu bar, the Dock and your windows back. Applications
keep running with their unsaved work.

System prompts, such as a password or a permission, appear above atowm.

## What works so far

Tried in a macOS 26.6 virtual machine:

- Safari, Finder, System Settings, TextEdit and Calculator with typing, clicks,
  scrolling, text selection, menus, save panels, several windows and live
  resizing
- login, a forced reboot, the emergency exit and recovery after a crash
- a Mac as a [remote](remote.md#on-a-mac), including lost connections

Not there yet:

- **One display.** Other displays keep the standard desktop.
- **Wayland applications draw without the GPU.** So does Sway.
- **Brightness, Bluetooth, power modes and restart** are missing from the system
  controls.
- **Games and protected video** may stay black.
- **Physical Macs** have not been tested, nor has any other version of macOS. The
  bridge uses [private interfaces](https://github.com/ToxicPine/Wawona/tree/atowm/Darwin/AppBridge#private-interfaces)
  that an update can change. It looks for each one and falls back where it can.

## How it fits together

```
macOS (WindowServer)
├── Wawona Desktop      one native window, a Wayland compositor inside
│   └── Sway            tiling, layer-shell, IPC
│       ├── atowm       bars, sidebar, launcher
│       ├── foot, …     Wayland applications
│       └── wawona-app  one process for each macOS application
└── TextEdit, …         the real windows, on a display nobody sees
```

[Wawona](https://wawona.io) provides the display that Sway draws into.
`wawona-app` captures each window of an application, shows it to Sway as a
Wayland window, and sends the input back. Sway therefore treats both kinds
alike. The real windows wait on a virtual display, which disappears with the
last bridge.

| Part | Where |
| --- | --- |
| Compositor host and application bridge | [Wawona fork](https://github.com/ToxicPine/Wawona/tree/atowm), one topic branch per change |
| Ports of Sway, wlroots, foot and WayVNC | [darwin/](../darwin/default.nix) and its patches |
| Linux interfaces that macOS lacks | [darwin/compat](../darwin/compat/compat.c) |
| Network, power, sound and camera events | [darwin/helper](../darwin/helper/main.m) |

### Why macOS stays underneath

Every macOS application draws through WindowServer. In the virtual machine a
root process can stop WindowServer and draw on the display itself, but Calculator
then starts without ever showing a window. A desktop without WindowServer could
only run Wayland and remote applications, so atowm covers the standard desktop
instead of removing it.

## Develop in a disposable Mac

`nix run .#macos-vm` manages a macOS guest with SSH, a console and snapshots.
Keep experiments with system settings in there.

```sh
nix run .#macos-vm -- create
nix run .#macos-vm -- push . src/atowm
nix run .#macos-vm -- ssh -- 'cd src/atowm && nix build .#nested .#desktop .#remote'
nix run .#macos-vm -- shot screen.png
nix run .#macos-vm -- restore clean
```

`create` downloads about 30 GB. The builds run the tests of each package.
