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
