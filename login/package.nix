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
  ui = builtins.fromTOML (builtins.readFile ../common/src/atowm_common/ui.toml);
  artwork = callPackage ../art/boot-login.nix { };
  theme = runCommand "atowm-login-theme" { } ''
    mkdir -p "$out"
    cp ${./greeter}/*.qml "$out/"
    cat > "$out/Theme.js" <<'EOF'
    .pragma library
    const colors = ${builtins.toJSON ui.colors}
    const notice = ${builtins.toJSON ui.notice}
    const vignette = ${builtins.toJSON ui.vignette.stops}
    EOF
    cp -r ${./greeter}/icons "$out/"
    cp ${../atowm/src/atowm/theme/art}/mesh.png "$out/"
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
