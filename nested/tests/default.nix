{ lib, runCommand, app, host, dbus, glib, grim, gnome-shell, mutter, gsettings-desktop-schemas
, adwaita-icon-theme, kdePackages, libxkbcommon, mesa, python3, sway-unwrapped, symlinkJoin, makeWrapper }:
let
  kde = host == "kde";
  desktop = if kde then [ kdePackages.kwin kdePackages.libkscreen kdePackages.breeze ]
    else if host == "sway" then [ adwaita-icon-theme ]
    else [ gnome-shell mutter gsettings-desktop-schemas adwaita-icon-theme ];
  # Trace both sides of Sway. Its clients can reuse the host connection's
  # object IDs, so keep their own client-side logs out of the trace.
  traced = app.override (args: {
    # Check that host-safe Alt alternatives follow a reassigned action.
    keybindings = lib.optionalAttrs (host == "gnome") { controls = "Super+Y"; };
    atowm = symlinkJoin {
      name = "atowm-test-session";
      paths = [ args.atowm ];
      passthru = { inherit (args.atowm) withTakeAction; };
      nativeBuildInputs = [ makeWrapper ];
      postBuild = ''
        wrapProgram "$out/bin/atowm" --unset WAYLAND_DEBUG
      '';
    };
  });
in runCommand "atowm-nested-${host}" {
  nativeBuildInputs = [ traced sway-unwrapped dbus glib grim libxkbcommon
    (python3.withPackages (p: [ p.pygobject3 ])) ] ++ desktop;
  XDG_DATA_DIRS = lib.makeSearchPath "share" ([ traced ] ++ desktop);
  XCURSOR_PATH = lib.makeSearchPath "share/icons" desktop;
  XCURSOR_THEME = if kde then "breeze_cursors" else "Adwaita";
  FONTCONFIG_FILE = app.fonts;
  __EGL_VENDOR_LIBRARY_FILENAMES = "${mesa}/share/glvnd/egl_vendor.d/50_mesa.json";
} ''
  export HOME=$TMPDIR/home XDG_RUNTIME_DIR=$TMPDIR/run XDG_SESSION_TYPE=wayland
  mkdir -m700 "$HOME" "$XDG_RUNTIME_DIR"
  export LIBGL_ALWAYS_SOFTWARE=1 GALLIUM_DRIVER=llvmpipe GSETTINGS_BACKEND=memory
  ${lib.optionalString (host == "gnome") ''
    # Share input sources between the test and Shell, isolated under the test HOME.
    export GSETTINGS_BACKEND=keyfile
    export GSETTINGS_SCHEMA_DIR=${gsettings-desktop-schemas}/share/gsettings-schemas/${gsettings-desktop-schemas.name}/glib-2.0/schemas
    gsettings set org.gnome.desktop.input-sources sources "[('xkb', 'us'), ('xkb', 'de')]"
  ''}
  export QT_QUICK_BACKEND=software KWIN_COMPOSE=Q
  export XDG_CURRENT_DESKTOP=${if kde then "KDE" else if host == "sway" then "sway" else "GNOME"}
  dbus-run-session --config-file=${dbus}/share/dbus-1/session.conf -- \
    timeout 45 python3 -u ${./host.py} ${host}
  touch "$out"
''
