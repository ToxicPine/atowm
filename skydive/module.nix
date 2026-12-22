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
      ${lib.concatStringsSep "\n" (lib.mapAttrsToList (chord: spec:
        "bindsym ${lib.optionalString (spec.locked or false) "--locked "}--no-repeat ${chord} exec ${waterfall}/bin/${spec.command}"
      ) (import ./shortcuts.nix))}
    '';
  };
}
