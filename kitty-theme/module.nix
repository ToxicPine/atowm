{ themeFor }:
{ config, lib, pkgs, ... }:
let
  renamed = name: lib.mkRenamedOptionModule
    [ "programs" "atowm" "nushell" name ]
    [ "programs" "atowm" "kitty" "enable" ];
in {
  key = "atowm/kitty-theme";
  imports = [ (renamed "kittyTheme") (renamed "footTheme") ];

  options.programs.atowm.kitty.enable =
    lib.mkEnableOption "the atowm Kitty theme with JetBrains Mono";

  config = lib.mkIf config.programs.atowm.kitty.enable {
    fonts.packages = [ pkgs.jetbrains-mono ];
    environment.etc."xdg/kitty/kitty.conf".source = "${themeFor pkgs}/share/atowm/kitty.conf";
  };
}
