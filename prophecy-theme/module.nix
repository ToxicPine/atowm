{ themeFor }:
{ config, lib, pkgs, ... }:
let cfg = config.programs.atowm;
in {
  config = lib.mkIf (cfg.enable && cfg.theme == "prophecy") {
    programs.atowm.themePackages = [ (themeFor pkgs) ];
    fonts.packages = with pkgs; [ dejavu_fonts orbitron jetbrains-mono ];
  };
}
