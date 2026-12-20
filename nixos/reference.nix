{ config, lib, pkgs, ... }:
let
  user = "user";
in {
  imports = [ ./boot.nix ];
  programs.atowm.workstation = { enable = true; inherit user; };

  system.stateVersion = "26.05";
  system.checks = [ (import ./check.nix { inherit pkgs config user; }) ];
  networking.hostName = lib.mkDefault "atowm";
  users.users.${user} = {
    isNormalUser = true;
    hashedPassword = "";
    extraGroups = [ "wheel" "networkmanager" ];
  };
  security.sudo.extraRules = [{
    users = [ user ];
    commands = [{ command = "ALL"; options = [ "NOPASSWD" ]; }];
  }];
  programs.direnv.settings.whitelist.prefix = [ "${config.users.users.${user}.home}/" ];
}
