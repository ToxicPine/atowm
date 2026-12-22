{ lib, python3, xkeyboard-config, callPackage, callPackages, uv2nix, pyproject-nix, pyproject-build-systems, withTakeAction ? false }:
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
    netifaces = python3.pkgs.netifaces;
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
    atowm = (member prev.atowm ./atowm).overrideAttrs (old: {
      preBuild = (old.preBuild or "") + ''
        cp ${callPackage ./art/notice.nix { }}/*.png src/atowm/theme/art/
        ${python3.interpreter} -I ${./atowm/layouts.py} \
          ${xkeyboard-config}/share/X11/xkb/rules/evdev.xml > src/atowm/status/layouts.json
        cp ${builtins.toFile "keybindings.json" (builtins.toJSON
          (import ./atowm/keybindings.nix { inherit lib; takeAction = withTakeAction; }).labels)} src/atowm/keybindings.json
      '';
    });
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
