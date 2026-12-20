{ themeFor }:
{ config, lib, pkgs, ... }:
let
  cfg = config.programs.atowm.nushell;
in {
  options.programs.atowm.nushell = {
    enable = lib.mkEnableOption "Nushell with the atowm theme";
    setDefaultShell = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Make Nushell the default login shell for accounts without an explicit shell.";
    };
  };

  config = lib.mkIf cfg.enable {
    users = lib.mkIf cfg.setDefaultShell {
      defaultUserShell = pkgs.nushell;
      users.root.shell = lib.mkOverride 990 pkgs.bashInteractive;
    };
    environment.shells = [ pkgs.nushell ];
    environment.systemPackages = [ pkgs.nushell (themeFor pkgs) ];
    environment.pathsToLink = [ "/share/nushell" ];
  };
}
