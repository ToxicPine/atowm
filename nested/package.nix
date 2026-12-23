{ lib, stdenv, callPackage, symlinkJoin, atowm, sway, palette, libdecor, runCommand, writeText
, writeTextFile, runtimeShell, shellcheck-minimal
, dbus, kitty, foot, makeFontsConf, dejavu_fonts, orbitron, jetbrains-mono, swaybg, keybindings ? {}
# Only macOS has these.
, wawona-desktop ? null, wawona-app ? null, foot-config ? null }:
let
  inherit (stdenv) isDarwin;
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
  # macOS applications copy to its pasteboard, Wayland ones to Sway.
  # An application with focus may pass it to another of its windows.
  macos = lib.optionalString isDarwin ''
    exec ${lib.getExe wawona-app} --clipboard
    focus_on_window_activation smart
  '';
  # A whole desktop also takes in applications that atowm did not start.
  configFor = desktop: ''
    include ${atowm}/share/atowm/base.conf
    ${bindings.sway}
    output * bg ${atowm}/share/atowm/mesh.png tile $atowmCanvas
    include ''${XDG_CONFIG_HOME:-$HOME/.config}/atowm/wallpaper.conf
    # Neither warps nor confinement can move the host pointer.
    mouse_warping none
    seat * pointer_constraint disable
    ${macos}
    ${lib.optionalString desktop "exec ${lib.getExe wawona-app} --all"}
    exec ${atowm}/bin/atowm session --config ${settings}
  '';
  # GLib would otherwise wait for launchd to own the session bus.
  busConfig = if isDarwin then runCommand "atowm-session-bus.conf" { } ''
    sed 's|<listen>.*</listen>|<listen>unix:tmpdir=/tmp</listen>|' ${dbus}/share/dbus-1/session.conf > "$out"
  '' else "${dbus}/share/dbus-1/session.conf";
  script = name: environment: text: writeTextFile {
    inherit name;
    destination = "/bin/${name}";
    executable = true;
    text = ''
      #!${runtimeShell}
      set -euo pipefail
    '' + lib.concatMapAttrsStringSep "" (key: value: "export ${key}=${value}\n") environment + text;
    checkPhase = ''
      ${runtimeShell} -n "''${target}"
      ${shellcheck-minimal}/bin/shellcheck --norc -x --enable=all --severity=style "''${target}"
    '';
    meta.mainProgram = name;
  };
  sessionFor = desktop: script (if isDarwin then "atowm-nested-session" else "atowm-nested") ({
    PATH = "\"${lib.makeBinPath [ compositor atowm dbus swaybg (if isDarwin then foot else kitty) ]}:\${PATH}\"";
    ATOWM_CONFIG = writeText "nested-sway.conf" (configFor desktop);
    ATOWM_NESTED = "1";
    ATOWM_DBUS_CONFIG = busConfig;
    FONTCONFIG_FILE = fonts;
  } // lib.optionalAttrs desktop {
    ATOWM_DESKTOP = "1";
  } // lib.optionalAttrs isDarwin {
    XDG_CONFIG_DIRS = foot-config;
    # There is no DRM device. Sway draws with the CPU into shared memory.
    WLR_RENDERER = "pixman";
    GDK_BACKEND = "wayland";
  }) (builtins.readFile ./run.sh);
  session = sessionFor false;
  desktop = callPackage ./packaging { inherit palette; };
  # macOS has no Wayland display to join, so bring one. Option is Super there,
  # which leaves Command shortcuts to applications.
  launcher = if isDarwin then script "atowm-nested" { } ''
    exec ${lib.getExe wawona-desktop} --title atowm --capture-keys --pc-modifiers \
      --icon ${desktop}/share/icons/hicolor/512x512/apps/atowm-nested.png \
      -- ${lib.getExe session} "$@"
  '' else session;
in symlinkJoin {
  name = "atowm-nested";
  paths = [ launcher desktop ];
  passthru = { inherit compositor fonts session; } // lib.optionalAttrs isDarwin {
    # The same session as the whole screen. See docs/macos.md.
    fullscreen = callPackage ../darwin/desktop { inherit wawona-desktop desktop; session = sessionFor true; };
  };
  meta = {
    description = "Run the atowm desktop in a window";
    mainProgram = "atowm-nested";
    platforms = lib.platforms.linux ++ lib.platforms.darwin;
  };
}
