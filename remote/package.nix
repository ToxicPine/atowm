{ lib, stdenvNoCC, makeWrapper, gobject-introspection, glib, wrapGAppsHook3
, sway-unwrapped, systemd, wayvnc, socat, dbus, xwayland, kitty, mesa, pythonSet }:
let
  env = pythonSet.mkVirtualEnv "atowm-remote-env" { atowm-remote = [ ]; };
  tools = [ sway-unwrapped systemd wayvnc socat dbus xwayland kitty ];
in stdenvNoCC.mkDerivation {
  pname = "atowm-remote";
  version = (builtins.fromTOML (builtins.readFile ./pyproject.toml)).project.version;
  dontUnpack = true;
  nativeBuildInputs = [ makeWrapper gobject-introspection wrapGAppsHook3 ];
  buildInputs = [ glib ];
  dontWrapGApps = true;
  doCheck = true;
  checkPhase = ''
    ${env}/bin/python -I -m unittest discover -s ${./tests} -v
  '';
  installPhase = ''
    mkdir -p "$out/bin"
  '';
  preFixup = ''
    for command in atowm-remote atowm-remote-host; do
      makeWrapper ${env}/bin/$command "$out/bin/$command" \
        "''${gappsWrapperArgs[@]}" --suffix XDG_DATA_DIRS : "${kitty}/share" \
        --set ATOWM_HEADLESS_EGL "${mesa}/share/glvnd/egl_vendor.d/50_mesa.json" \
        --prefix PATH : "$out/bin:${lib.makeBinPath tools}"
    done
  '';
  meta = {
    mainProgram = "atowm-remote";
    platforms = lib.platforms.linux;
    description = "SSH workspace helper and headless application host";
  };
}
