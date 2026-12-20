{ runCommand, atowm, sway-unwrapped, makeFontsConf, dejavu_fonts, dbus
, gdk-pixbuf, librsvg, orbitron, jetbrains-mono
, gtk3, gtk-vnc, gtk-layer-shell, wmenu, gobject-introspection, wayvnc, grim, wtype, util-linux, foot, gitMinimal, libnotify }:
runCommand "atowm-session-test" {
  nativeBuildInputs = [
    atowm sway-unwrapped dbus libnotify wayvnc grim wtype util-linux foot wmenu gitMinimal gobject-introspection
    atowm.env
  ];
  buildInputs = [ gtk3 gtk-vnc gtk-layer-shell ];
  FONTCONFIG_FILE = makeFontsConf { fontDirectories = [ dejavu_fonts orbitron jetbrains-mono ]; };
} ''
  export HOME=$TMPDIR/home XDG_RUNTIME_DIR=$TMPDIR/run
  mkdir -m 700 "$HOME" "$XDG_RUNTIME_DIR"
  export WLR_BACKENDS=headless WLR_RENDERER=pixman WLR_LIBINPUT_NO_DEVICES=1
  export GSETTINGS_BACKEND=memory
  # This test imports the shell directly, outside the GTK application wrapper.
  export GDK_PIXBUF_MODULE_FILE="$TMPDIR/loaders.cache"
  ${gdk-pixbuf.dev}/bin/gdk-pixbuf-query-loaders \
    ${librsvg}/lib/gdk-pixbuf-2.0/*/loaders/*.so > "$GDK_PIXBUF_MODULE_FILE"
  dbus-run-session --config-file=${dbus}/share/dbus-1/session.conf -- bash ${../tests/integration/session.sh} ${../tests/integration/session.py} ${atowm}/share/atowm/sway.conf
  touch "$out"
''
