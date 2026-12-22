{ clientFor, codexFor }:
{ config, lib, pkgs, ... }:
let
  cfg = config.programs.atowm.codex;
  server = pkgs.runCommand "atowm-codex-server" { nativeBuildInputs = [ pkgs.makeWrapper ]; } ''
    mkdir -p "''${out}/bin"
    makeWrapper ${pkgs.python3}/bin/python "''${out}/bin/atowm-codex-server" \
      --add-flags "-I ${./server.py}" --prefix PATH : "${lib.makeBinPath [ cfg.package pkgs.systemd ]}"
  '';
in {
  options.programs.atowm.codex = {
    enable = lib.mkEnableOption "the Codex launcher and workspace hooks";
    server.enable = lib.mkEnableOption "an on-demand Codex app-server for SSH workspaces";
    package = lib.mkOption {
      type = lib.types.package;
      default = codexFor pkgs;
      defaultText = "The pinned Codex CLI from nixpkgs-unstable";
      description = "Codex CLI with Unix app-server transport and proxy support.";
    };
  };
  config = lib.mkMerge [
    (lib.mkIf cfg.enable {
      environment.systemPackages = [ (clientFor pkgs cfg.package) ];
    })
    (lib.mkIf cfg.server.enable {
      environment.systemPackages = [ server cfg.package ];
      systemd.user.services.atowm-codex = {
        description = "Shared Codex app-server for SSH workspaces";
        path = [ "/run/current-system/sw" ];
        serviceConfig = {
          Type = "exec";
          RuntimeDirectory = "atowm-codex";
          RuntimeDirectoryMode = "0700";
          UMask = "0077";
          ExecStart = "${cfg.package}/bin/codex app-server --listen unix://%t/atowm-codex/server.sock";
          Restart = "on-failure";
          TimeoutStopSec = 15;
        };
      };
    })
  ];
}
