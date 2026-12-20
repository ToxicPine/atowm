{ runCommand, atowm, sway, makeFontsConf, dejavu_fonts, dbus, mesa
, gdk-pixbuf, librsvg, adwaita-icon-theme, orbitron, jetbrains-mono
, gtk3, gtk-vnc, gtk-layer-shell, wmenu, gobject-introspection, wayvnc, grim, wtype, util-linux, kitty, gitMinimal, libnotify }:
runCommand "atowm-session-test" {
  nativeBuildInputs = [
    atowm sway dbus libnotify wayvnc grim wtype util-linux kitty wmenu gitMinimal gobject-introspection
    atowm.env
  ];
  buildInputs = [ gtk3 gtk-vnc gtk-layer-shell ];
  __EGL_VENDOR_LIBRARY_FILENAMES = "${mesa}/share/glvnd/egl_vendor.d/50_mesa.json";
  FONTCONFIG_FILE = makeFontsConf { fontDirectories = [ dejavu_fonts orbitron jetbrains-mono ]; };
} ''
  export HOME=$TMPDIR/home XDG_RUNTIME_DIR=$TMPDIR/run
  mkdir -m 700 "$HOME" "$XDG_RUNTIME_DIR"
  # Our --norc Bash fixtures lack prompt integration. Kitty otherwise treats
  # each idle test shell as a running job and waits for a second confirmation.
  mkdir -p "$HOME/.config/kitty"
  echo 'confirm_os_window_close 2' > "$HOME/.config/kitty/kitty.conf"
  export WLR_BACKENDS=headless WLR_RENDERER=pixman WLR_LIBINPUT_NO_DEVICES=1
  export GSETTINGS_BACKEND=memory LIBGL_ALWAYS_SOFTWARE=1 GALLIUM_DRIVER=llvmpipe LP_NUM_THREADS=2
  # This test imports the shell directly, outside the GTK application wrapper.
  export XDG_DATA_DIRS="${kitty}/share:${adwaita-icon-theme}/share:$XDG_DATA_DIRS"
  export GDK_PIXBUF_MODULE_FILE="$TMPDIR/loaders.cache"
  ${gdk-pixbuf.dev}/bin/gdk-pixbuf-query-loaders \
    ${librsvg}/lib/gdk-pixbuf-2.0/*/loaders/*.so > "$GDK_PIXBUF_MODULE_FILE"
  dbus-run-session --config-file=${dbus}/share/dbus-1/session.conf -- bash ${./integration/session.sh} ${./integration/session.py} ${atowm}/share/atowm/sway.conf
  touch "$out"
''
