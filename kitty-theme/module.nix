{ themeFor }:
{ config, lib, pkgs, ... }:
let
  cfg = config.programs.atowm.kitty;
  theme = "${themeFor pkgs}/share/atowm/kitty.conf";
in {
  key = "atowm/kitty-theme";

  options.programs.atowm.kitty.enable =
    lib.mkEnableOption "the atowm Kitty theme with JetBrains Mono";
  options.programs.atowm.kitty.extraConfig = lib.mkOption {
    type = lib.types.lines;
    default = "";
    description = "Additional Kitty settings loaded after the theme.";
  };

  config = lib.mkIf cfg.enable {
    fonts.packages = [ pkgs.jetbrains-mono ];
    environment.etc."xdg/kitty/kitty.conf".source =
      if cfg.extraConfig == "" then theme else pkgs.writeText "kitty.conf" ''
        include ${theme}
        ${cfg.extraConfig}
      '';
  };
}
