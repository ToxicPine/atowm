{ lib, stdenvNoCC, makeWrapper, python3, gtk3, gtk-vnc, gtk-layer-shell, wmenu
, gobject-introspection, sway-unwrapped, grim, wayvnc, pipewire, gitMinimal, iw, util-linux
, foot, adwaita-icon-theme, gsettings-desktop-schemas, wrapGAppsHook3
, callPackage, callPackages, uv2nix, pyproject-nix, pyproject-build-systems }:
let
  src = lib.fileset.toSource {
    root = ../.;
    fileset = lib.fileset.unions [
      ../pyproject.toml ../uv.lock
      (lib.fileset.fileFilter (f: f.hasExt "py" || f.hasExt "css" || f.hasExt "png") ../src)
    ];
  };
  workspace = uv2nix.lib.workspace.loadWorkspace { workspaceRoot = ../.; };
  hacks = callPackages pyproject-nix.build.hacks { };
  # Match the system's GLib and Cairo ABIs, keeping uv's dependency metadata.
  native = _final: prev: lib.mapAttrs (name: from:
    assert from.version == prev.${name}.version;
    hacks.nixpkgsPrebuilt { inherit from; prev = prev.${name}; }
  ) {
    pygobject = python3.pkgs.pygobject3;
    pycairo = python3.pkgs.pycairo;
    netifaces = python3.pkgs.netifaces;
  };
  pythonSet = (callPackage pyproject-nix.build.packages {
    python = python3;
  }).overrideScope (lib.composeManyExtensions [
    pyproject-build-systems.overlays.wheel
    (workspace.mkPyprojectOverlay { sourcePreference = "wheel"; })
    native
    (final: prev: {
      atowm = prev.atowm.overrideAttrs { inherit src; };
      pygobject-stubs = prev.pygobject-stubs.overrideAttrs (old: {
        PYGOBJECT_STUB_CONFIG = "Gtk3,Gdk3";
        nativeBuildInputs = old.nativeBuildInputs ++ final.resolveBuildSystem { setuptools = [ ]; };
      });
    })
  ]);
  env = pythonSet.mkVirtualEnv "atowm-env" workspace.deps.default;
  tools = [ sway-unwrapped grim wayvnc pipewire gitMinimal iw util-linux foot wmenu ];
in stdenvNoCC.mkDerivation {
  pname = "atowm";
  version = (builtins.fromTOML (builtins.readFile ../pyproject.toml)).project.version;
  dontUnpack = true;
  nativeBuildInputs = [ makeWrapper gobject-introspection wrapGAppsHook3 gitMinimal ];
  buildInputs = [ gtk3 gtk-vnc gtk-layer-shell adwaita-icon-theme gsettings-desktop-schemas ];
  passthru = {
    inherit env;
    runtimeTools = tools;
    devEnv = pythonSet.mkVirtualEnv "atowm-dev" (workspace.deps.default // {
      pygobject-stubs = [ ];
    });
  };
  dontWrapGApps = true;
  doCheck = true;
  checkPhase = ''
    ${env}/bin/python -I -m unittest discover -s ${../tests} -v
  '';
  installPhase = ''
    mkdir -p $out/bin $out/share/atowm
    ln -s ${env}/${python3.sitePackages}/atowm/theme/art/*.png $out/share/atowm/
    ln -s ${env}/bin/atowmctl $out/bin/atowmctl
    cp ${../config/sway.conf} $out/share/atowm/sway.conf
  '';
  preFixup = ''
    makeWrapper ${env}/bin/atowm $out/bin/atowm \
      "''${gappsWrapperArgs[@]}" --prefix PATH : "$out/bin:${lib.makeBinPath tools}"
  '';
  meta = {
    mainProgram = "atowm";
    platforms = lib.platforms.linux;
    description = "Task-oriented Sway session with recursive, independently controllable tiles";
  };
}
