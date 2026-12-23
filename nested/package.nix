{ lib, callPackage, symlinkJoin, atowm, sway, palette, libdecor, runCommand, writeText
, writeTextFile, runtimeShell, shellcheck-minimal
, dbus, kitty, makeFontsConf, dejavu_fonts, orbitron, jetbrains-mono, swaybg, keybindings ? {} }:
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
  bindings = import ./keybindings.nix {
    inherit lib;
    overrides = keybindings;
    takeAction = atowm.withTakeAction;
  };
  settings = writeText "nested-session.json" (builtins.toJSON {
    keybindings = bindings.labels;
  });
  config = writeText "nested-sway.conf" ''
    include ${atowm}/share/atowm/base.conf
    ${bindings.sway}
    output * bg ${atowm}/share/atowm/mesh.png tile $atowmCanvas
    include ''${XDG_CONFIG_HOME:-$HOME/.config}/atowm/wallpaper.conf
    # Neither warps nor confinement can move the host pointer.
    mouse_warping none
    seat * pointer_constraint disable
    exec ${atowm}/bin/atowm session --config ${settings}
  '';
  launcher = writeTextFile {
    name = "atowm-nested";
    destination = "/bin/atowm-nested";
    executable = true;
    text = ''
      #!${runtimeShell}
      set -euo pipefail
      export PATH="${lib.makeBinPath [ compositor atowm dbus kitty swaybg ]}:''${PATH}"
      export ATOWM_COMPOSITOR=sway ATOWM_CONFIG=${config}
      export ATOWM_NESTED=1
      export ATOWM_DBUS_CONFIG=${dbus}/share/dbus-1/session.conf
      export FONTCONFIG_FILE=${fonts}
    '' + builtins.readFile ./run.sh;
    checkPhase = ''
      ${runtimeShell} -n "''${target}"
      ${shellcheck-minimal}/bin/shellcheck --norc -x --enable=all --severity=style "''${target}"
    '';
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
