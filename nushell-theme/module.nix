{ themeFor }:
{ config, lib, pkgs, ... }:
let
  cfg = config.programs.atowm.nushell;
  theme = themeFor pkgs;
in {
  imports = [
    (lib.mkRenamedOptionModule
      [ "programs" "atowm" "nushell" "footTheme" ]
      [ "programs" "atowm" "nushell" "kittyTheme" ])
  ];

  options.programs.atowm.nushell = {
    enable = lib.mkEnableOption "Nushell as the default login shell with the atowm theme";
    kittyTheme = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Provide matching Kitty colors, font and padding under /etc/xdg.";
    };
  };

  config = lib.mkIf cfg.enable {
    users.defaultUserShell = pkgs.nushell;
    users.users.root.shell = lib.mkOverride 990 pkgs.bashInteractive;
    environment.shells = [ pkgs.nushell ];
    environment.systemPackages = [ pkgs.nushell theme ];
    environment.pathsToLink = [ "/share/nushell" ];
    fonts.packages = lib.mkIf cfg.kittyTheme [ pkgs.jetbrains-mono ];
    environment.etc."xdg/kitty/kitty.conf" = lib.mkIf cfg.kittyTheme {
      source = "${theme}/share/atowm/kitty.conf";
    };
  };
}
