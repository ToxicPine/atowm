{ lib, atowm, sway, palette, libdecor, adwaita-icon-theme, runCommand, writeText, writeShellApplication, dbus, kitty, makeFontsConf
, dejavu_fonts, orbitron, jetbrains-mono, swaybg }:
let
  # The Cairo plugin shares the host connection. The GTK plugin would open
  # a second connection to Sway itself during startup.
  framePatch = runCommand "atowm-frame.patch" { } ''
    ${palette.render} < ${./frame.patch} > "$out"
  '';
  decor = libdecor.overrideAttrs (old: {
    patches = (old.patches or [ ]) ++ [ framePatch ];
    postPatch = (old.postPatch or "") + ''
      ${palette.render} < ${./header.h} > src/plugins/cairo/header.h
      substituteInPlace src/plugins/cairo/libdecor-cairo.c --replace-fail \
        '@meridian@' '${atowm}/share/atowm/meridian.png'
    '';
    mesonFlags = old.mesonFlags ++ [ "-Dgtk=disabled" "-Ddbus=disabled" ];
  });
  # Keep cursor transport changes local to the nested Wayland backend.
  hostCursor = input: if lib.getName input == "wlroots" then
    input.overrideAttrs (old: { patches = (old.patches or [ ]) ++ [ ./cursor.patch ]; })
    else input;
  compositor = sway.overrideAttrs (old: {
    patches = old.patches ++ [ ./sway.patch ];
    postPatch = old.postPatch + ''
      cp ${./window.h} include/sway/window.h
      cp ${./window.c} sway/window.c
    '';
    buildInputs = map hostCursor old.buildInputs ++ [ decor ];
  });
  fonts = makeFontsConf {
    fontDirectories = [ dejavu_fonts orbitron jetbrains-mono ];
    includes = [
      (writeText "nested-fonts.conf" ''
        <fontconfig>
          <alias><family>monospace</family><prefer><family>JetBrains Mono</family></prefer></alias>
        </fontconfig>
      '')
      "/etc/fonts/conf.d"
    ];
  };
  # Super+N, Super+P and others can belong to the outer desktop. Derive
  # alternate chords from the same bindings, including hold/release pairs.
  alternateKeys = runCommand "nested-shortcuts.conf" { } ''
    sed -n '/^bindsym /s/Mod4+/Mod4+Mod1+/p' ${atowm}/share/atowm/sway.conf > "$out"
  '';
  config = writeText "nested-sway.conf" ''
    include ${atowm}/share/atowm/sway.conf
    include ${alternateKeys}
    output * bg ${atowm}/share/atowm/mesh.png tile
    seat * xcursor_theme Adwaita 24
    bindsym Mod4+Shift+e exit
    bindsym Mod4+Mod1+Shift+e exit
    exec ${atowm}/bin/atowm session
  '';
in writeShellApplication {
  name = "atowm-nested";
  runtimeInputs = [ compositor atowm dbus kitty swaybg ];
  runtimeEnv = {
    XCURSOR_THEME = "Adwaita";
    XCURSOR_SIZE = "24";
    XCURSOR_PATH = "${adwaita-icon-theme}/share/icons";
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
