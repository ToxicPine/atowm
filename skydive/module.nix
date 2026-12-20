{ config, lib, pkgs, ... }:
let
  cfg = config.programs.atowm;
  waterfall = pkgs.callPackage ./package.nix { };
in {
  options.programs.atowm.waterfall.enable =
    lib.mkEnableOption "Waterfall Skydive sharing, status and shortcuts";

  config = lib.mkIf (cfg.enable && cfg.waterfall.enable) {
    programs.atowm.statusItems = [ "waterfall" ];
    environment.systemPackages = [ waterfall pkgs.adwaita-icon-theme ];
    programs.atowm.extraSwayConfig = lib.mkBefore ''
      for_window [app_id="^io\.github\.ToxicPine\.Waterfall$"] floating enable
      exec ${waterfall}/bin/waterfall serve
      bindsym --no-repeat Mod4+Shift+g exec ${waterfall}/bin/waterfall toggle
      bindsym --locked --no-repeat Mod4+Shift+x exec ${waterfall}/bin/waterfall force-stop
      bindsym --no-repeat Mod4+Shift+k exec ${waterfall}/bin/waterfall command
      bindsym --no-repeat Mod4+Shift+m exec ${waterfall}/bin/waterfall mute
      bindsym --no-repeat Mod4+Shift+comma exec ${waterfall}/bin/waterfall-preferences
    '';
  };
}
