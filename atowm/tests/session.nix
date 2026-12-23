{ lib, linkFarm, writeText, runCommand, atowm, remote, viewer, sway, makeFontsConf, dejavu_fonts, dbus, mesa, pipewire, wireplumber
, stdenv, wayland, wayland-scanner, wayland-protocols, wlroots_0_20, libxkbcommon
, gdk-pixbuf, librsvg, orbitron, jetbrains-mono
, gtk3, gtk-layer-shell, gtk-vnc, gobject-introspection, grim, wl-clipboard, wtype, util-linux, kitty, xmessage, gitMinimal, libnotify }:
let
  actionApp = atowm.override { withTakeAction = true; };
  keys = app: overrides: import ../keybindings.nix {
    inherit lib overrides;
    clipboard = true;
    session = true;
    takeAction = app.withTakeAction;
  };
  defaults = keys atowm {};
  custom = keys atowm {
    launcher = [ "Alt+F2" "Super+Y" ];
    controls = "Alt+F3";
    session = "Super+Shift+P";
    sidebar = "Super+U";
    new = null;
    inbox = null;
    history = null;
    tray = null;
    guideHold = null;
  };
  swayConfig = app: bindings: writeText "test-sway.conf" ''
    include ${app}/share/atowm/base.conf
    ${bindings.sway}
  '';
  probe = runCommand "atowm-placement-probe" {
    nativeBuildInputs = [ stdenv.cc wayland-scanner ];
    buildInputs = [ wayland libxkbcommon ];
  } ''
    xml=${wayland-protocols}/share/wayland-protocols/stable/xdg-shell/xdg-shell.xml
    wayland-scanner client-header "$xml" xdg-shell.h
    wayland-scanner private-code "$xml" xdg-shell.c
    activation=${wayland-protocols}/share/wayland-protocols/staging/xdg-activation/xdg-activation-v1.xml
    wayland-scanner client-header "$activation" xdg-activation.h
    wayland-scanner private-code "$activation" xdg-activation.c
    for protocol in virtual-keyboard wlr-virtual-pointer; do
      xml=${wlroots_0_20.src}/protocol/$protocol-unstable-v1.xml
      wayland-scanner client-header "$xml" "$protocol.h"
      wayland-scanner private-code "$xml" "$protocol.c"
    done
    mkdir -p "$out/bin"
    cc -I. ${./integration/devices.c} virtual-keyboard.c wlr-virtual-pointer.c \
      -lwayland-client -lxkbcommon -o "$out/bin/test-devices"
    cc -I. ${./integration/probe.c} xdg-shell.c xdg-activation.c -lwayland-client -o "$out/bin/placement-probe"
  '';
  # Each scenario gets a private home, runtime directory, and bus. Nix can
  # run them concurrently and reuse the others when one fixture changes.
  check = app: name: extra: bindings: command: runCommand "atowm-${name}-test" {
    nativeBuildInputs = extra ++ [
      app sway dbus libnotify grim wl-clipboard wtype util-linux kitty xmessage gitMinimal gobject-introspection
      app.devEnv probe
    ];
    TEST_KEYS = builtins.toJSON bindings.labels;
    buildInputs = [ gtk3 gtk-layer-shell gtk-vnc ];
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
    export XDG_DATA_DIRS="${app.desktopData}''${XDG_DATA_DIRS:+:$XDG_DATA_DIRS}"
    for dir in ${gtk3}/share/gsettings-schemas/*; do
      export XDG_DATA_DIRS="$dir:$XDG_DATA_DIRS"
    done
    export GDK_PIXBUF_MODULE_FILE="$TMPDIR/loaders.cache"
    ${gdk-pixbuf.dev}/bin/gdk-pixbuf-query-loaders \
      ${librsvg}/lib/gdk-pixbuf-2.0/*/loaders/*.so > "$GDK_PIXBUF_MODULE_FILE"
    # Sway crashes when /dev/shm is full. A Nix sandbox has its own, but other
    # builds share the host's, often 64 MiB in a container. Mount a private one there.
    private=()
    { read -r; read -r shm; } < <(df --output=size -k /dev/shm)
    if (( shm < 256 * 1024 )); then
      private=(unshare --map-root-user --mount sh -c 'mount -t tmpfs -o size=256m tmpfs /dev/shm && exec "$@"' sh)
    fi
    "''${private[@]}" dbus-run-session --config-file=${dbus}/share/dbus-1/session.conf -- ${command}
    touch "$out"
  '';
  desktopFor = app: name: extra: bindings: script: timeout:
    check app name extra bindings "bash ${./integration/session.sh} ${script} ${swayConfig app bindings} ${toString timeout}";
  desktop = desktopFor atowm;
  # Include the shared fixture without making either scenario depend on the other.
  withFixtures = script: let
    src = lib.fileset.toSource {
      root = ./integration;
      fileset = lib.fileset.unions [ script ./integration/desktop.py ];
    };
  in "${src}/${baseNameOf script}";
in linkFarm "atowm-session-test" {
  action = desktopFor actionApp "take-action" [
    (runCommand "take-action-ssh" {} ''
      mkdir -p $out/bin
      echo '#!${actionApp.devEnv}/bin/python' > $out/bin/ssh
      cat ${./integration/action_ssh.py} >> $out/bin/ssh
      chmod +x $out/bin/ssh
    '')
  ] (keys actionApp {}) (withFixtures ./integration/take_action.py) 120;
  audio = check atowm "audio" [ pipewire wireplumber ] defaults "timeout 40 python ${./integration/audio.py}";
  keybindings = desktop "keybindings" [] custom ./integration/keybindings.py 40;
  keyboard = desktop "keyboard" [] defaults (withFixtures ./integration/keyboard.py) 40;
  remote = desktop "remote-session" [ remote viewer ] defaults ./integration/remote.py 50;
  session = desktop "desktop-session" [ viewer ] defaults (withFixtures ./integration/session.py) 180;
  tray = desktop "tray" [] defaults (withFixtures ./integration/tray.py) 60;
}
