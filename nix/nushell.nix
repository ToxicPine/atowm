{ config, lib, pkgs, ... }:
let
  cfg = config.programs.atowm.nushell;
  theme = pkgs.callPackage ./theme.nix { };
in {
  options.programs.atowm.nushell = {
    enable = lib.mkEnableOption "Nushell as the default login shell with the atowm theme";
    footTheme = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Provide matching Foot colors, font and padding under /etc/xdg.";
    };
  };

  config = lib.mkIf cfg.enable {
    users.defaultUserShell = pkgs.nushell;
    # Keep a POSIX-compatible recovery shell unless the host explicitly chose one.
    users.users.root.shell = lib.mkOverride 990 pkgs.bashInteractive;
    environment.shells = [ pkgs.nushell ];
    environment.systemPackages = [ pkgs.nushell theme ];
    environment.pathsToLink = [ "/share/nushell" ];
    fonts.packages = lib.mkIf cfg.footTheme [ pkgs.jetbrains-mono ];
    environment.etc."xdg/foot/foot.ini" = lib.mkIf cfg.footTheme {
      source = "${theme}/share/atowm/foot.ini";
    };
  };
}
