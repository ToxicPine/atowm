{ agentNames, cliFor, agentFor }:
{ config, lib, pkgs, ... }:
let
  cfg = config.programs.atowm;
  agent = name: {
    enable = lib.mkEnableOption "the ATOWM ${name} launcher and workspace hooks";
    package = lib.mkOption {
      type = lib.types.package;
      default = cliFor pkgs name;
      defaultText = "The pinned ${name} CLI from nixpkgs-unstable";
      description = "Command-line client run by the workspace launcher.";
    };
  };
in {
  options.programs.atowm = lib.genAttrs agentNames agent;
  config.environment.systemPackages = map (name: agentFor pkgs name cfg.${name}.package)
    (lib.filter (name: cfg.${name}.enable) agentNames);
}
