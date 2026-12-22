# Desktop shell

From the repository root on Linux, run `nix build ./atowm` or start the shell in an existing Sway session with `nix run ./atowm -- session`. Use [atowm’s Sway build](sway/default.nix) (`nix build .#sway`) for [Super hold and release](sway/hold.patch), [background input](sway/input.c) and [native window control](../docs/controllers.md#native-window-control).

## Development

Keep the [uv workspace](../pyproject.toml) together. Run `nix develop` at the root, then `nix flake check ./atowm` for type checks, unit tests and a headless Sway session with Kitty.

- [Sway focus patches](sway/upstream/README.md) include standalone reproductions for stock Sway.
- [Session](src/atowm/session) owns Sway IPC, outputs and focus.
- [Workspaces](src/atowm/workspaces) renders the [task catalogue](src/atowm/model.py), project picker and history.
- [UI](src/atowm/ui) provides shared controls and motion. [Theme](src/atowm/theme) holds GTK styles and artwork.
- [Scopes](src/atowm/scopes) enforces [controller permissions](../docs/controllers.md).

To add a top-bar integration, implement [StatusItem](src/atowm/status/item.py) and [register it](src/atowm/integrations/__init__.py). Publish updates on the GTK thread. One provider serves all monitors. See the [Waterfall module](../skydive/module.nix) for activation and key bindings.

The flake exports the default package, `overlays.default` and `lib.mkPackage pkgs`. Supplied package sets must match the PyGObject, Pycairo and netifaces versions in [uv.lock](../uv.lock).

## Keyboard shortcuts

[The Nix catalogue](keybindings.nix) resolves [user overrides](../docs/keybindings.md) into Sway commands and labels for the session. Add actions there and reference their names in [keyboard help](src/atowm/ui/shortcuts.py). Native commands run in Sway. Shell actions use the existing `nop atowm-…` binding events and focus queue. The package ships the common Sway settings separately so installed and nested sessions can each include exactly one keymap.

## Dialogs

[Overlay](src/atowm/ui/overlay.py) sizes search dialogs, forms, System controls and Help to half the monitor’s logical width, clamped to 588–828 pixels. Set `compact = True` for simple choices and confirmations. These use a third of the width, clamped to 400–480 pixels. Both shrink further to keep 16 pixels clear on each side. Keep the frame width steady when filtering results. Use `Overlay.confirmation` and `confirmation_key` for a compact confirmation with Cancel focused first. VNC notices fit inside the viewer’s tile.

List a dialog’s controls in `focus_order`, or override `tab_order()` for a changing page. The overlay skips hidden and disabled controls, appends Close and wraps in both directions. Use `selection_index` for arrow, page and endpoint keys. Pass the focused widget so text fields and sliders keep their editing keys. Use [KeyHints](src/atowm/ui/widgets.py) for the ordinary actions and their modifier variants. Use `watch_modifiers` for matching badges.

## Startup

`atowm session` validates its [environment](src/atowm/environment.py) before it loads GTK, then its [settings](src/atowm/settings.py) from the file that the Nix module writes. A bad value stops it with an error that names the variable. Both results are immutable and passed to the code that needs them. Add new variables as `Environment` fields. Ruff rejects other environment reads in the shell and [common](../common/src/atowm_common).

Nix compiles data that never changes at run time into the packages: the palette, shared UI metrics, keyboard labels and [XKB layout codes](layouts.py).

## System state

[SystemState](src/atowm/status/state.py) starts once per shell. D-Bus name watches and filtered signals, the existing PipeWire stream, and output events invalidate only the relevant readings. A short timer batches bursts. A slower pass covers missed events and hardware without notifications. Device I/O runs on a dedicated worker pool. GTK owns subscriptions and publishes changes.

A [State](src/atowm/reading.py) immediately replays its last reading to each subscriber. Detach on window destruction. A successful empty query can establish absence. Keep failures and blocked devices distinct from missing hardware. Views request changes through device methods. The shared [device queue](src/atowm/status/device.py) serializes reads, writes and verification across panel lifetimes. Views own only presentation choices, such as which display a brightness slider targets.

[PipeWire](src/atowm/status/capture.py) tracks the live input and output nodes. Only a live graph with no inputs establishes that the microphone is absent. Changes to WirePlumber’s default metadata trigger a fresh routing lookup because the stream can omit deleted keys.

The [notification feed](src/atowm/notifications/feed.py) derives unread count from inbox history. Do Not Disturb is a separate preference. The bell observes both. The preview stack publishes only the page selected for display after scrolling and modal suppression. Capture activity combines PipeWire, direct recorders and optional integrations once for every output.

### Local desktop events

One local reader can subscribe through the per-display [event socket](../common/src/atowm_common/events.py) in the user runtime directory. Its mode is `0600`. Any process running as the same user can receive notification preview text. A displayed page describes the cards the shell presents, including text that may be ellipsized. It cannot establish that a person saw them or that the screen was unlocked.

Each preview carries the Wayland output name, or null if GTK cannot identify it. Positions and hardware models cannot uniquely identify an output.

The first packet contains a snapshot. Subsequent packets replace one [topic](src/atowm/session/topics.py) at a time. Topics cover the visible preview page, Do Not Disturb, capture activity, connectivity and signal strength, confirmed default output level and optional battery. Pending volume or routing changes remain private to the controls until confirmed. A failed default lookup is distinct from an empty audio graph. Inbox contents, unread counts, network names, addresses and device error details stay local to the shell.

The [publisher](src/atowm/session/events.py) subscribes only while connected. It coalesces changes per topic until the next GTK idle callback. A blocked reader is disconnected and can reconnect for a fresh snapshot. The stream is private to this repository and supplies no control commands.

## Workspace updates

[Desktops](src/atowm/session/desktops.py) reads workspace changes off the GTK thread and queues focus-dependent shortcuts behind outstanding reads. The [shell](src/atowm/session/shell.py) decides which actions require fresh focus. Privacy shortcuts always run immediately. The Sway subscription resynchronizes on its first tick after startup or reconnection. Explicit commands can require immediate read-back before launching a client or closing a workspace. Fetch fresh trees for pane and tab geometry, since layout changes can occur without a matching event.

[Worktrees](src/atowm/workspaces/worktrees.py) keeps one Git HEAD watch per linked checkout in the workspace catalogue. The rail and switcher subscribe to branch changes. A numbered guide uses a snapshot so the targets stay in place during selection.

[SSH connections](src/atowm/session/ssh.py) follow visible workspaces. Bars and rows subscribe to the connection and login name. Numbered guides use the last known name. The SSH outage timer runs independently of the clock. Remote projects skip local Git discovery.

[Remote applications](src/atowm/session/applications.py) share one desktop catalogue and icon cache per connection. The launcher subscribes while open. SSH login, reconnect and `refresh-apps` start background discovery. The host checks the project directory when launching an app.
