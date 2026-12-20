{ lib, atowm, sway, libdecor, writeText, writeShellApplication, dbus, foot, makeFontsConf
, dejavu_fonts, orbitron, jetbrains-mono, swaybg }:
let
  # The Cairo plugin shares the host connection. The GTK plugin would open
  # a second connection to Sway itself during startup.
  decor = libdecor.overrideAttrs (old: {
    mesonFlags = old.mesonFlags ++ [ "-Dgtk=disabled" ];
  });
  compositor = sway.overrideAttrs (old: {
    patches = old.patches ++ [ ./sway.patch ];
    postPatch = old.postPatch + ''
      cp ${./window.h} include/sway/window.h
      cp ${./window.c} sway/window.c
    '';
    buildInputs = old.buildInputs ++ [ decor ];
  });
  fonts = makeFontsConf { fontDirectories = [ dejavu_fonts orbitron jetbrains-mono ]; };
  config = writeText "nested-sway.conf" ''
    include ${atowm}/share/atowm/sway.conf
    output * bg ${atowm}/share/atowm/mesh.png tile
    bindsym Mod4+Shift+e exit
    exec ${atowm}/bin/atowm session
  '';
in writeShellApplication {
  name = "atowm-nested";
  runtimeInputs = [ compositor atowm dbus foot swaybg ];
  runtimeEnv = {
    ATOWM_CONFIG = config;
    ATOWM_DBUS_CONFIG = "${dbus}/share/dbus-1/session.conf";
    FONTCONFIG_FILE = fonts;
  };
  text = builtins.readFile ./run.sh;
  passthru = { inherit compositor fonts; };
  meta = {
    mainProgram = "atowm-nested";
    platforms = lib.platforms.linux;
  };
}
