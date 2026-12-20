# atowm desktop shell

This directory is a standalone uv project and Nix flake. It builds the GTK shell, the `atowm` CLI and the Sway bindings they use. The flake supports x86-64 and ARM64 Linux. Its development shell also supports macOS for type checks and portable tests.

[tools/](tools/README.md) contains the standalone `atowmctl` client. The desktop uses it as a local uv dependency and includes the command. Run `nix build .#tools` to build only the client.

## Use the package

From this directory on Linux, run `nix build` or `nix run . -- --help`. Inside an existing Sway session, `nix run . -- session` starts the shell. The shortcut configuration is in [config/sway.conf](config/sway.conf) and installed at `result/share/atowm/sway.conf`. The package alone does not register a display manager session.

Another flake can use a copy of this directory as an input. This example assumes the copy is named `app` inside the consuming flake.

```nix
{
  inputs.atowm.url = "path:./app";

  outputs = { atowm, ... }: {
    packages.aarch64-linux.default = atowm.packages.aarch64-linux.default;
  };
}
```

For a remote Git repository, add `?dir=python` to the repository's flake URL. Choose one of these interfaces in the consuming flake.

| Interface | Use |
| --- | --- |
| `atowm.packages.${system}.default` | Use the package with its pinned dependencies. |
| `atowm.overlays.default` | Add `pkgs.atowm` to an existing nixpkgs package set. |
| `atowm.lib.mkPackage pkgs` | Build with a supplied package set without installing an overlay. |

The overlay and package function use the supplied GTK and Python libraries. Their PyGObject, Pycairo and netifaces versions must match [uv.lock](uv.lock).

## Develop

```sh
nix develop
uv lock --check
uv run --locked ty check --error-on-warning src tests
uv run --locked ruff check src tests
uv run --locked python -m unittest discover -s tests -v
```

On Linux, the shell uses the uv2nix environment. Set `PYTHONPATH=src` when running Python to try source edits without rebuilding. Run `nix flake check` to test the packaged code in headless Sway. The integration suite uses the installed bindings and real Foot terminals. The portable tests run without GTK or a compositor.

## Code layout

The entry point in [__main__.py](src/atowm/__main__.py) loads GTK only for the session command. [model.py](src/atowm/model.py) holds the task catalogue and recursive layout model. [projects.py](src/atowm/projects.py) handles directories and Git worktrees.

| Package under [src/atowm](src/atowm) | Responsibility |
| --- | --- |
| `session` | Shell lifecycle, Sway IPC, monitor placement and navigation targets |
| `workspaces` | Sidebar, project selection, creation, switching and history |
| `scopes` | Control protocol, grants, independent Sway displays and viewers |
| `notifications` | Message feed, D-Bus service, previews and inbox |
| `status` | Top bars, network state and capture indicators |
| `ui` | GTK bindings, shared controls, motion and keyboard guides |
| `theme` | CSS, artwork, monitor accents and terminal palette generation |
