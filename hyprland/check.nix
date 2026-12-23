# The generated configuration, the bundled shortcuts and the translations.
{ pkgs, nixosSystem, modules, packages }:
let
  inherit (pkgs) lib;
  evaluate = settings: (nixosSystem {
    system = pkgs.stdenv.hostPlatform.system;
    modules = [ modules.default { system.stateVersion = "26.05"; programs.atowm = settings; } ];
  }).config;
  sessionOf = host: lib.findFirst (package: package ? lua) null
    host.services.displayManager.sessionPackages;
  plain = evaluate { enable = true; };
  default = evaluate { enable = true; hyprland.enable = true; };
  custom = evaluate {
    enable = true;
    polkitAgent.enable = false;
    keybindings = {
      launcher = [ "Super+U" "Alt+F2" ]; history = null; guideHold = null;
      microphone = "XF86AudioMicMute"; help = "Super+Ctrl+Alt+PageUp";
    };
    clipboard.enable = true;
    wallpaper = {
      color = "#102030";
      outputs."DP-1" = { image = ../atowm/src/atowm/theme/art/mesh.png; mode = "center"; };
    };
    hyprland = {
      enable = true;
      theme = "prophecy";
      colorScheme = "dark";
      extraConfig = "hl.monitor({ output = 'eDP-1', mode = 'preferred', position = 'auto', scale = 1.5 })";
    };
  };
  agent = "atowm-hyprland-polkit-agent";
  names = host: map (session: session.name) host.programs.atowm.login.sessions;
  # Cargo builds outside Nix use this copy.
  bundled = builtins.fromJSON (builtins.readFile ./crates/core/keybindings.json);
  catalogue = import ../atowm/keybindings.nix { inherit lib; session = true; };
in
assert bundled == catalogue.labels;
assert sessionOf plain == null && !plain.programs.hyprland.enable;
assert names plain == [ "atowm" "Sway" ] && names default == [ "atowm" "atowm (Hyprland)" "Sway" ];
assert default.systemd.user.services ? ${agent} && !(custom.systemd.user.services ? ${agent});
pkgs.runCommand "atowm-hyprland-session-check" {
  nativeBuildInputs = [ pkgs.hyprland pkgs.gettext pkgs.shellcheck pkgs.jq ];
} ''
  export HOME="$TMPDIR" XDG_RUNTIME_DIR="$TMPDIR"
  for lua in ${(sessionOf default).lua} ${(sessionOf custom).lua}; do
    Hyprland --verify-config --config "$lua"
  done
  jq -e '.appearance == { theme: "prophecy", colorScheme: "dark" }
    and .keybindings.clipboard == [ "Super+Shift+V" ]
    # The default picture belongs to the theme, unless something else about it changed.
    and .wallpaper.default.color == "#102030"
    and .wallpaper.outputs."DP-1".mode == "center"' ${(sessionOf custom).settings}
  jq -e '.wallpaper == { default: null, outputs: {} }' ${(sessionOf default).settings}
  for theme in adwaita prophecy; do
    test -f "${packages.hyprland}/share/atowm/themes/$theme/theme.toml"
  done

  shellcheck -o all ${./po/update.sh}
  cp -r --no-preserve=mode ${lib.fileset.toSource { root = ./.; fileset = lib.fileset.unions [ ./crates ./po ]; }} source
  # A new message needs an entry in every translation. Run po/update.sh, then translate it.
  bash source/po/update.sh
  diff -ru ${./po} source/po
  for translation in source/po/*.po; do
    test -z "$(msgattrib --untranslated "$translation")"
  done
  touch "$out"
''
