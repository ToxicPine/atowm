{ lib, runCommand, writeShellApplication, writeText, cage, dbus, quickshell, systemd
, callPackage, sessions, enableMotion ? true }:
let
  # Only these store scripts can be launched. Usernames and responses never
  # participate in command construction.
  config = writeText "atowm-login.json" (builtins.toJSON {
    motion = enableMotion;
    sessions = lib.imap0 (index: session: {
      inherit (session) name;
      command = lib.getExe (writeShellApplication {
        name = "atowm-session-${toString index}";
        text = "exec ${lib.escapeShellArgs session.command}";
      });
    }) sessions;
    systemctl = lib.getExe' systemd "systemctl";
  });
  palette = callPackage ../common/palette.nix { };
  ui = builtins.fromTOML (builtins.readFile ../common/ui.toml);
  artwork = callPackage ../art/boot-login.nix { };
  prophecy = callPackage ../prophecy-theme/package.nix { };
  theme = runCommand "atowm-login-theme" { } ''
    mkdir -p "$out"
    cp ${./ui}/*.qml "$out/"
    ${palette.render} > "$out/Theme.js" <<'EOF'
    .pragma library
    const colors = $colors
    const notice = ${builtins.toJSON ui.notice}
    const vignette = ${builtins.toJSON ui.vignette.stops}
    EOF
    mkdir "$out/icons"
    for icon in ${./ui}/icons/*.svg; do
      ${palette.render} < "$icon" > "$out/icons/$(basename "$icon")"
    done
    cp ${../prophecy-theme/art/mesh.png} "$out/mesh.png"
    cp ${prophecy.notice}/*.png "$out/"
    cp ${artwork}/deck.png "$out/"
    printf 'const settings = ' > "$out/Settings.js"
    cat ${config} >> "$out/Settings.js"
  '';
in writeShellApplication {
  name = "atowm-greeter";
  text = ''
    ulimit -c 0
    export XDG_CACHE_HOME="$XDG_RUNTIME_DIR"
    export QT_QUICK_CONTROLS_STYLE=Basic
    exec ${lib.getExe' systemd "systemd-cat"} --identifier=atowm-greeter \
      ${lib.getExe' dbus "dbus-run-session"} -- ${lib.getExe cage} -s -d -m last -- \
      ${lib.getExe quickshell} --path ${theme} --no-color --log-rules 'quickshell.service.greetd.debug=false'
  '';
  passthru = { inherit theme; };
}
