{ lib, stdenv, stdenvNoCC, makeWrapper, gobject-introspection, glib, wrapGAppsHook3
, gtk3, librsvg, adwaita-icon-theme, gsettings-desktop-schemas
, sway-unwrapped, systemd, wayvnc, neatvnc, socat, dbus, xwayland, kitty, mesa, zmx
# Only macOS has these.
, atowm-mac ? null, wawona-app ? null
, pythonSet }:
let
  inherit (stdenv) isDarwin;
  env = pythonSet.mkVirtualEnv "atowm-remote-env" { atowm-remote = [ ]; atowm-tools = [ ]; };
  # Neat VNC 1.0.4 otherwise redraws the entire desktop after a 1x1 idle probe.
  server = wayvnc.override {
    neatvnc = neatvnc.overrideAttrs (old: {
      patches = (old.patches or [ ]) ++ lib.optional (old.version == "1.0.4") ./neatvnc-layout.patch;
    });
  };
  tools = [ sway-unwrapped server socat ]
    ++ (if isDarwin then [ atowm-mac wawona-app ] else [ systemd dbus xwayland kitty ]);
  data = [ adwaita-icon-theme ] ++ lib.optional (!isDarwin) kitty;
in stdenvNoCC.mkDerivation {
  pname = "atowm-remote";
  version = (builtins.fromTOML (builtins.readFile ./pyproject.toml)).project.version;
  dontUnpack = true;
  nativeBuildInputs = [ makeWrapper gobject-introspection wrapGAppsHook3 ];
  buildInputs = [ glib gtk3 librsvg adwaita-icon-theme gsettings-desktop-schemas ];
  dontWrapGApps = true;
  doCheck = true;
  checkPhase = ''
    ${env}/bin/python -I -m unittest discover -s ${./tests} -v
  '';
  installPhase = ''
    mkdir -p "$out/bin"
    ln -s ${env}/bin/atowmctl "$out/bin/atowmctl"
    # SSH terminals probe zmx directly, outside the remote helper's wrapper.
    ln -s ${lib.getExe zmx} "$out/bin/zmx"
  '';
  doInstallCheck = true;
  installCheckPhase = ''
    HOME="$TMPDIR" XDG_RUNTIME_DIR="$TMPDIR" PATH="$out/bin" zmx --version
  '';
  preFixup = ''
    for command in atowm-remote atowm-remote-host${lib.optionalString isDarwin " atowm-remote-display"}; do
      makeWrapper ${env}/bin/$command "$out/bin/$command" \
        "''${gappsWrapperArgs[@]}" --suffix XDG_DATA_DIRS : "${lib.makeSearchPath "share" data}" \
        ${lib.optionalString (!isDarwin) "--set ATOWM_HEADLESS_EGL ${mesa}/share/glvnd/egl_vendor.d/50_mesa.json"} \
        --prefix PATH : "$out/bin:${lib.makeBinPath tools}"
    done
  '';
  meta = {
    mainProgram = "atowm-remote";
    platforms = lib.platforms.linux ++ lib.platforms.darwin;
    description = "SSH workspace helper and headless application host";
  };
}
