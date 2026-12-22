{ lib, stdenvNoCC, makeWrapper, gobject-introspection, gtk3, gtk-vnc
, gsettings-desktop-schemas, wrapGAppsHook3, openssh, libnotify, pythonSet }:
let
  env = pythonSet.mkVirtualEnv "atowm-viewer-env" { atowm-viewer = [ ]; };
in stdenvNoCC.mkDerivation {
  pname = "atowm-viewer";
  version = (builtins.fromTOML (builtins.readFile ./pyproject.toml)).project.version;
  dontUnpack = true;
  nativeBuildInputs = [ makeWrapper gobject-introspection wrapGAppsHook3 ];
  buildInputs = [ gtk3 gtk-vnc gsettings-desktop-schemas ];
  dontWrapGApps = true;
  doCheck = true;
  checkPhase = ''
    ${env}/bin/python -I -m unittest discover -s ${./tests} -v
  '';
  installPhase = ''
    mkdir -p "$out/bin"
  '';
  preFixup = ''
    makeWrapper ${env}/bin/atowm-ssh "$out/bin/atowm-ssh" --prefix PATH : "${lib.makeBinPath [ openssh ]}"
    makeWrapper ${env}/bin/atowm-viewer "$out/bin/atowm-viewer" \
      "''${gappsWrapperArgs[@]}" --prefix PATH : "${lib.makeBinPath [ openssh libnotify ]}"
  '';
  meta = {
    mainProgram = "atowm-viewer";
    platforms = lib.platforms.linux ++ lib.platforms.darwin;
    description = "Reconnecting GTK VNC viewer for SSH workspaces";
  };
}
