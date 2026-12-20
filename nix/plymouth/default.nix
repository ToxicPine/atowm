{ config, lib, pkgs, ... }:
let
  cfg = config.programs.atowm.plymouth;
in {
  options.programs.atowm.plymouth.enable = lib.mkEnableOption "the atowm Plymouth splash and unlock theme";

  config = lib.mkIf cfg.enable {
    boot.plymouth = {
      enable = true;
      theme = "atowm";
      themePackages = [ (pkgs.callPackage ./theme.nix { plymouth = config.boot.plymouth.package; }) ];
    };
    boot.kernelParams = [ "quiet" ];
  };
}
