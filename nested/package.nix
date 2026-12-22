{ lib, callPackage, symlinkJoin, atowm, sway, palette, libdecor, runCommand, writeText, writeShellApplication
, dbus, kitty, makeFontsConf, dejavu_fonts, orbitron, jetbrains-mono, swaybg }:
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
    '';
    mesonFlags = old.mesonFlags ++ [ "-Dgtk=disabled" "-Ddbus=disabled" ];
  });
  # Keep the host window's input and scale handling local to nested Sway.
  isWlroots = input: lib.getName input == "wlroots";
  nestedWlroots = input: if isWlroots input then
    input.overrideAttrs (old: { patches = (old.patches or [ ]) ++ [ ./wlroots.patch ]; })
    else input;
  compositor = sway.overrideAttrs (old: {
    patches = old.patches ++ [ ./sway.patch ];
    postPatch = old.postPatch + ''
      cp ${./window.h} include/sway/window.h
      cp ${./window.c} sway/window.c
    '';
    buildInputs = assert lib.count isWlroots old.buildInputs == 1;
      map nestedWlroots old.buildInputs ++ [ decor ];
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
  # alternate chords while keeping the bare Super hold and release shared.
  alternateKeys = runCommand "nested-shortcuts.conf" { } ''
    sed -n '/^bindsym /s/Mod4+/Mod4+Mod1+/p' ${atowm}/share/atowm/sway.conf > "$out"
  '';
  config = writeText "nested-sway.conf" ''
    include ${atowm}/share/atowm/sway.conf
    include ${alternateKeys}
    output * bg ${atowm}/share/atowm/mesh.png tile $atowmCanvas
    include ''${XDG_CONFIG_HOME:-$HOME/.config}/atowm/wallpaper.conf
    # Neither warps nor confinement can move the host pointer.
    mouse_warping none
    seat * pointer_constraint disable
    bindsym Mod4+Shift+e exit
    bindsym Mod4+Mod1+Shift+e exit
    exec ${atowm}/bin/atowm session
  '';
  launcher = writeShellApplication {
    name = "atowm-nested";
    runtimeInputs = [ compositor atowm dbus kitty swaybg ];
    runtimeEnv = {
      ATOWM_CONFIG = config;
      ATOWM_NESTED = "1";
      ATOWM_DBUS_CONFIG = "${dbus}/share/dbus-1/session.conf";
      FONTCONFIG_FILE = fonts;
    };
    text = builtins.readFile ./run.sh;
  };
  desktop = callPackage ./packaging { inherit palette; };
in symlinkJoin {
  name = "atowm-nested";
  paths = [ launcher desktop ];
  passthru = { inherit compositor fonts; };
  meta = {
    description = "Run the atowm desktop in a Wayland window";
    mainProgram = "atowm-nested";
    platforms = lib.platforms.linux;
  };
}
