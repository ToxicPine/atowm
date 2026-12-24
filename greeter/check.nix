{ pkgs, modules, nixosSystem }:
let
  lib = pkgs.lib;
  evaluate = module: settings: (nixosSystem {
    system = pkgs.stdenv.hostPlatform.system;
    modules = [ module { system.stateVersion = "26.05"; programs.atowm = settings; } ];
  }).config;
  plain = evaluate modules.default { enable = true; };
  combined = evaluate modules.default {
    enable = true;
    plymouth.enable = true;
    login.enable = true;
  };
  splash = evaluate modules.plymouth { plymouth.enable = true; };
  standalone = evaluate modules.login {
    login.enable = true;
    login.sessions = [{ name = "Test"; command = [ "/bin/false" ]; }];
  };
  greeter = pkgs.callPackage ./package.nix { inherit (combined.programs.atowm.login) sessions; };
  # A second session, so that the conversation covers choosing one.
  moving = greeter.override {
    sessions = combined.programs.atowm.login.sessions ++ standalone.programs.atowm.login.sessions;
  };
  still = moving.override { enableMotion = false; };
  fonts = pkgs.makeFontsConf {
    fontDirectories = [ pkgs.dejavu_fonts pkgs.orbitron pkgs.jetbrains-mono ];
  };
in
assert !plain.boot.plymouth.enable && !plain.services.greetd.enable;
assert splash.boot.plymouth.theme == "atowm" && !splash.services.greetd.enable;
assert standalone.services.greetd.enable && !standalone.boot.plymouth.enable;
assert standalone.hardware.graphics.enable;
assert combined.systemd.services.greetd.serviceConfig.Type == "exec";
assert lib.hasSuffix "quit --retain-splash" (lib.last combined.systemd.services.plymouth-quit.serviceConfig.ExecStart);
assert combined.security.pam.services.greetd.startSession;
assert combined.services.greetd.settings.default_session.user == "greeter";
assert combined.services.greetd.settings.default_session.command == lib.getExe greeter;
assert map (s: s.name) combined.programs.atowm.login.sessions == [ "atowm" ];
pkgs.runCommand "atowm-login-check" {
  nativeBuildInputs = with pkgs; [ quickshell cage wtype grim dbus python3 ty ruff ];
  FONTCONFIG_FILE = fonts;
} ''
  set -eu
  dir=${combined.boot.initrd.systemd.contents."/etc/plymouth/themes".source}/atowm
  test -s "$dir/throbber-0060.png"
  test -s "$dir/progress-0033.png"
  cmp "$dir/watermark.png" ${greeter.theme}/deck.png
  test -f "$dir/entry.png"
  grep -Fx '[updates]' "$dir/atowm.plymouth"
  grep -Fx "ImageDir=$dir" "$dir/atowm.plymouth"
  export HOME=$TMPDIR/home XDG_RUNTIME_DIR=$TMPDIR/run
  mkdir -m 700 "$HOME" "$XDG_RUNTIME_DIR"
  ty check --error-on-warning ${./tests/conversation.py}
  ruff check --no-cache ${./tests/conversation.py}
  export WLR_BACKENDS=headless WLR_RENDERER=pixman WLR_LIBINPUT_NO_DEVICES=1
  export QT_QPA_PLATFORM=wayland QT_QUICK_BACKEND=software QT_QUICK_CONTROLS_STYLE=Basic
  dbus-run-session --config-file=${pkgs.dbus}/share/dbus-1/session.conf -- \
    cage -d -- bash ${./tests/headless.sh} ${./tests/conversation.py} ${moving.theme} ${still.theme}
  touch "$out"
''
