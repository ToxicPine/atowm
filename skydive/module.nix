{ config, lib, pkgs, ... }:
let
  cfg = config.programs.atowm;
  waterfall = pkgs.callPackage ./package.nix { };
  gtkTheme = pkgs.callPackage ../gtk4-theme/package.nix { selector = "window.command"; };
  theme = pkgs.runCommand "waterfall-gtk4.css" { } ''
    cat ${gtkTheme}/share/atowm/gtk4.css ${./theme.css} > "$out"
  '';
in {
  options.programs.atowm.waterfall.enable =
    lib.mkEnableOption "Waterfall Skydive sharing, status and shortcuts";

  config = lib.mkIf (cfg.enable && cfg.waterfall.enable) {
    programs.atowm.statusItems = [ "waterfall" ];
    environment.etc."xdg/waterfall/style.css".source = theme;
    environment.systemPackages = [ waterfall pkgs.adwaita-icon-theme ];
    programs.atowm.extraSwayConfig = lib.mkBefore ''
      for_window [app_id="^io\.github\.ToxicPine\.Waterfall$"] floating enable
      exec ${waterfall}/bin/waterfall serve
      bindsym --no-repeat Mod4+Shift+g exec ${waterfall}/bin/waterfall toggle
      bindsym --locked --no-repeat Mod4+Shift+x exec ${waterfall}/bin/waterfall force-stop
      bindsym --no-repeat Mod4+Shift+m exec ${waterfall}/bin/waterfall mute
      bindsym --no-repeat Mod4+Shift+comma exec ${waterfall}/bin/waterfall-preferences
    '';
  };
}
