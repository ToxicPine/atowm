# The session in a window of another Wayland desktop.
{ lib, callPackage, symlinkJoin, writeText, writeTextFile, runtimeShell, shellcheck-minimal
, hyprland, aquamarine, libdecor, dbus, kitty, adwaita-icon-theme
, atowm, palette, keybindings ? { }, sshHosts ? [ ]
, theme ? "adwaita", themePackages ? [ ], colorScheme ? "system" }:
let
  # The Cairo plugin shares the host connection, and the colours follow libadwaita's header bars.
  frame = libdecor.overrideAttrs (old: {
    postPatch = (old.postPatch or "") + lib.concatStrings (lib.mapAttrsToList (name: color: ''
      sed -i 's/^static const uint32_t ${name} = .*/static const uint32_t ${name} = 0xFF${color};/' \
        src/plugins/cairo/libdecor-cairo.c
    '') {
      COL_TITLE = "2E2E32"; COL_TITLE_INACT = "222226"; COL_BUTTON_MIN = "434347"; COL_BUTTON_MAX = "434347";
      COL_BUTTON_CLOSE = "434347"; COL_BUTTON_INACT = "2E2E32"; COL_SYM = "FFFFFF"; COL_SYM_ACT = "FFFFFF";
    });
    mesonFlags = old.mesonFlags ++ [ "-Dgtk=disabled" "-Ddbus=disabled" ];
  });
  backend = aquamarine.overrideAttrs (old: {
    patches = (old.patches or [ ]) ++ [ ./aquamarine.patch ];
    postPatch = (old.postPatch or "") + ''
      cp ${./window.hpp} src/backend/HostWindow.hpp
      cp ${./window.cpp} src/backend/HostWindow.cpp
    '';
    buildInputs = old.buildInputs ++ [ frame ];
  });
  # Hyprland learns the window's scale and the host's keyboard layouts from Aquamarine.
  compositor = (hyprland.override { aquamarine = backend; }).overrideAttrs (old: {
    patches = (old.patches or [ ]) ++ [ ./hyprland.patch ];
  });
  plugin = callPackage ../atowm/plugin/package.nix { hyprland = compositor; };
  bindings = import ./keybindings.nix { inherit lib; overrides = keybindings; };
  settings = writeText "atowm-nested.json" (builtins.toJSON {
    nested = true;
    appearance = { inherit theme colorScheme; };
    keybindings = bindings.labels;
    inherit sshHosts;
  });
  config = writeText "atowm-nested.lua" (import ../atowm/nix/session.nix {
    inherit lib;
    inherit (bindings) keysyms;
    nested = true;
    plugin = "${plugin}/${plugin.library}";
    shell = "${lib.getExe' atowm "atowm-shell"} --config ${settings}";
    extraConfig = ''
      -- A window can have any size, so a scale rarely divides it evenly.
      hl.config({
        debug = { disable_scale_checks = true },
        misc = { disable_watchdog_warning = true }, -- the launcher owns this compositor
      })
      hl.on("monitor.removed", function(monitor)
        if monitor.name:find("^WAYLAND") then hl.dispatch(hl.dsp.exit()) end
      end)
    '';
  });
  launcher = writeTextFile {
    name = "atowm-nested";
    destination = "/bin/atowm-nested";
    executable = true;
    text = ''
      #!${runtimeShell}
      set -euo pipefail
      export PATH="${lib.makeBinPath [ compositor atowm dbus kitty ]}:''${PATH}"
      export XDG_DATA_DIRS="${lib.makeSearchPath "share" ([ adwaita-icon-theme ] ++ themePackages)}:''${XDG_DATA_DIRS:-/usr/local/share:/usr/share}"
      export XCURSOR_THEME="''${XCURSOR_THEME:-Adwaita}" XCURSOR_SIZE="''${XCURSOR_SIZE:-24}"
      export ATOWM_CONFIG=${config}
      export ATOWM_DBUS_CONFIG=${dbus}/share/dbus-1/session.conf
    '' + builtins.readFile ./run.sh;
    checkPhase = ''
      ${runtimeShell} -n "''${target}"
      ${shellcheck-minimal}/bin/shellcheck --norc -x --enable=all --severity=style "''${target}"
      HOME=$TMPDIR XDG_RUNTIME_DIR=$TMPDIR ${lib.getExe compositor} --verify-config --config ${config}
    '';
  };
  desktop = callPackage ./packaging { inherit palette; };
in symlinkJoin {
  name = "atowm-nested";
  paths = [ launcher desktop ];
  passthru = { inherit backend compositor plugin config settings; };
  meta = {
    description = "Run the atowm desktop in a Wayland window";
    mainProgram = "atowm-nested";
    platforms = lib.platforms.linux;
  };
}
