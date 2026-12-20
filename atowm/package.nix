{ lib, callPackage, stdenvNoCC, makeWrapper, python3, gtk3, gtk-vnc, gtk-layer-shell, wmenu
, gobject-introspection, sway-unwrapped, grim, wayvnc, pipewire, gitMinimal, iw, util-linux
, kitty, adwaita-icon-theme, gsettings-desktop-schemas, wrapGAppsHook3
, pythonSet }:
let
  palette = callPackage ../common/palette.nix { };
  env = pythonSet.mkVirtualEnv "atowm-env" { atowm = [ ]; };
  tools = [ sway-unwrapped grim wayvnc pipewire gitMinimal iw util-linux kitty wmenu ];
in stdenvNoCC.mkDerivation {
  pname = "atowm";
  version = (builtins.fromTOML (builtins.readFile ./pyproject.toml)).project.version;
  dontUnpack = true;
  nativeBuildInputs = [ makeWrapper gobject-introspection wrapGAppsHook3 gitMinimal ];
  buildInputs = [ gtk3 gtk-vnc gtk-layer-shell adwaita-icon-theme gsettings-desktop-schemas ];
  passthru = {
    inherit env;
    runtimeTools = tools;
    devEnv = pythonSet.mkVirtualEnv "atowm-dev" {
      atowm = [ ];
      pygobject-stubs = [ ];
    };
  };
  dontWrapGApps = true;
  doCheck = true;
  checkPhase = ''
    ${env}/bin/python -I -m unittest discover -s ${./tests} -v
  '';
  installPhase = ''
    mkdir -p $out/bin $out/share/atowm
    ln -s ${env}/${python3.sitePackages}/atowm/theme/art/*.png $out/share/atowm/
    ln -s ${env}/bin/atowmctl $out/bin/atowmctl
    ${palette.render} < ${./config/sway.conf} > "$out/share/atowm/sway.conf"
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
