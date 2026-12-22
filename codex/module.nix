{ clientFor, codexFor }:
{ config, lib, pkgs, ... }:
let
  cfg = config.programs.atowm.codex;
in {
  options.programs.atowm.codex = {
    enable = lib.mkEnableOption "the Codex launcher and workspace hooks";
    package = lib.mkOption {
      type = lib.types.package;
      default = codexFor pkgs;
      defaultText = "The pinned Codex CLI from nixpkgs-unstable";
      description = "Codex CLI with Unix app-server transport and session hooks.";
    };
  };
  config = lib.mkIf cfg.enable {
    environment.systemPackages = [ (clientFor pkgs cfg.package) ];
  };
}
