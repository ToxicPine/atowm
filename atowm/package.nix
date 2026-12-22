{ lib, callPackage, stdenvNoCC, makeWrapper, python3, gtk3, gtk-layer-shell
, gobject-introspection, sway-unwrapped, grim, pipewire, wireplumber, systemd, brightnessctl, ddcutil, gitMinimal, iw, util-linux
, kitty, adwaita-icon-theme, gsettings-desktop-schemas, wrapGAppsHook3
, openssh
, pythonSet }:
let
  viewer = callPackage ../viewer/package.nix { inherit pythonSet; };
  palette = callPackage ../common/palette.nix { };
  env = pythonSet.mkVirtualEnv "atowm-env" { atowm = [ ]; };
  desktopData = lib.makeSearchPath "share" [ kitty adwaita-icon-theme ];
  tools = [ sway-unwrapped grim pipewire wireplumber systemd brightnessctl ddcutil gitMinimal iw util-linux kitty
    openssh viewer ];
in stdenvNoCC.mkDerivation {
  pname = "atowm";
  version = (builtins.fromTOML (builtins.readFile ./pyproject.toml)).project.version;
  dontUnpack = true;
  nativeBuildInputs = [ makeWrapper gobject-introspection wrapGAppsHook3 gitMinimal ];
  buildInputs = [ gtk3 gtk-layer-shell adwaita-icon-theme gsettings-desktop-schemas ];
  passthru = {
    inherit env desktopData;
    runtimeTools = tools;
    devEnv = pythonSet.mkVirtualEnv "atowm-dev" {
      atowm = [ ];
      atowm-remote = [ ];
      atowm-codex = [ ];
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
    makeWrapper ${env}/bin/on-remote "''${out}/bin/on-remote" \
      --prefix PATH : "${lib.makeBinPath [ kitty viewer ]}"
    makeWrapper ${env}/bin/atowm $out/bin/atowm \
      "''${gappsWrapperArgs[@]}" --suffix XDG_DATA_DIRS : "${desktopData}" \
      --prefix PATH : "$out/bin:${lib.makeBinPath tools}"
  '';
  meta = {
    mainProgram = "atowm";
    platforms = lib.platforms.linux;
    description = "Task-oriented Sway session with workspace-scoped window control";
  };
}
