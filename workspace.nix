{ lib, python3, callPackage, callPackages, uv2nix, pyproject-nix, pyproject-build-systems }:
let
  workspace = uv2nix.lib.workspace.loadWorkspace { workspaceRoot = ./.; };
  hacks = callPackages pyproject-nix.build.hacks { };

  # Keep GTK's Python bindings on the same ABI as the native libraries.
  native = _: prev: lib.mapAttrs (name: from:
    assert from.version == prev.${name}.version;
    hacks.nixpkgsPrebuilt { inherit from; prev = prev.${name}; }
  ) {
    pygobject = python3.pkgs.pygobject3;
    pycairo = python3.pkgs.pycairo;
    websockets = python3.pkgs.websockets;
  };

  # Changes to packaging, tests or other workspace members need no new wheel.
  member = package: root: package.overrideAttrs {
    src = lib.fileset.toSource {
      inherit root;
      fileset = lib.fileset.unions [ (root + "/pyproject.toml") (root + "/src") ];
    };
  };
in (callPackage pyproject-nix.build.packages {
  python = python3;
}).overrideScope (lib.composeManyExtensions [
  pyproject-build-systems.overlays.wheel
  (workspace.mkPyprojectOverlay { sourcePreference = "wheel"; })
  native
  (final: prev: {
    atowm-action = member prev.atowm-action ./action;
    atowm-codex = member prev.atowm-codex ./coding-harness/codex;
    atowm-harness = member prev.atowm-harness ./coding-harness/common;
    atowm-common = (member prev.atowm-common ./common).overrideAttrs (old: {
      preBuild = (old.preBuild or "") + ''
        cp ${callPackage ./common/palette.nix { }} src/atowm_common/palette.json
        cp ${builtins.toFile "ui.json" (builtins.toJSON
          (builtins.fromTOML (builtins.readFile ./common/ui.toml)))} src/atowm_common/ui.json
      '';
    });
    atowm-remote = member prev.atowm-remote ./remote;
    atowm-viewer = member prev.atowm-viewer ./viewer;
    atowm-tools = member prev.atowm-tools ./tools;
    pygobject-stubs = prev.pygobject-stubs.overrideAttrs (old: {
      PYGOBJECT_STUB_CONFIG = "Gtk3,Gdk3";
      nativeBuildInputs = old.nativeBuildInputs ++ final.resolveBuildSystem { setuptools = [ ]; };
    });
  })
])
