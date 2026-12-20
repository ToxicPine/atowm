{ inputs }:
{ config, lib, pkgs, ... }:
let
  user = "atowm";
  browser = "org.qutebrowser.qutebrowser.desktop";
  direnvHook = pkgs.writeTextDir "share/nushell/vendor/autoload/60-direnv-instant.nu" ''
    source ${config.programs.direnv-instant.package}/share/direnv-instant/nushell.nu
  '';
in {
  imports = [
    inputs.self.nixosModules.default
    inputs.determinate.nixosModules.default
    inputs.agents.nixosModules.default
    inputs.agents.nixosModules.t3code
    inputs.direnv-instant.nixosModules.default
    ./boot.nix
  ];

  system.stateVersion = "26.05";
  system.checks = [ (import ./check.nix { inherit pkgs config user; }) ];
  networking.hostName = lib.mkDefault "atowm";
  users.users.${user} = {
    isNormalUser = true;
    extraGroups = [ "wheel" "networkmanager" ];
  };

  programs.atowm = {
    enable = true;
    kitty.enable = true;
    # Without a multiplexer socket direnv-instant falls back to blocking.
    kitty.extraConfig = ''
      allow_remote_control socket-only
      listen_on unix:''${XDG_RUNTIME_DIR}/kitty-{kitty_pid}
    '';
    nushell.enable = true;
    waterfall.enable = true;
    plymouth.enable = true;
    login.enable = true;
  };

  # agents.nix adds the signed Numtide cache alongside cache.nixos.org.
  nix.settings.experimental-features = [ "nix-command" "flakes" ];
  programs.direnv-instant.enable = true;
  programs.direnv.nix-direnv.enable = true;
  # Nushell logins don't source /etc/profile.
  environment.sessionVariables.DIRENV_CONFIG = "/etc/direnv";
  environment.systemPackages = [
    pkgs.git
    pkgs.qutebrowser
    config.services.codex-remote-control.package
    direnvHook
  ];
  xdg.mime.defaultApplications = {
    "text/html" = browser;
    "x-scheme-handler/http" = browser;
    "x-scheme-handler/https" = browser;
  };

  programs.skills = {
    defaults.targets = [ ".agents/skills" ".codex/skills" ];
    users.${user}.skills = {
      vercel-browser = {
        source = inputs.agent-browser-skills.outPath;
        discovery.paths = [ "skills" "skill-data" ];
        select = [ "agent-browser" "dogfood" ];
      };
      vercel-desktop = {
        source = inputs.agent-desktop-skills.outPath;
        discovery.paths = [ "skills" ];
        select = [ "agent-desktop" "agent-desktop-macos" ];
      };
      googleworkspace = {
        source = inputs.google-skills.outPath;
        discovery.paths = [ "skills" ];
        select = [ "*" ];
      };
      xs = {
        source = inputs.miscellaneous-skills.outPath;
        discovery.paths = [ "skills" ];
      };
    };
  };
  services.xs = { enable = true; inherit user; };
  services.t3code = {
    enable = true;
    inherit user;
    openFirewall = false;
  };

  networking.networkmanager.enable = true;
  services.tailscale = {
    enable = true;
    useRoutingFeatures = "client";
    extraSetFlags = [ "--ssh" "--accept-routes" ];
  };

  services.fwupd.enable = true;
  services.flatpak.enable = true;
  security.rtkit.enable = true;
  services.pipewire = {
    enable = true;
    alsa.enable = true;
    pulse.enable = true;
  };

  services.printing = {
    enable = true;
    webInterface = false;
    listenAddresses = [ ];
  };
  # CUPS ships a launcher for its web UI even when the UI is disabled.
  environment.extraSetup = lib.mkBefore ''
    rm -f "$out/share/applications/cups.desktop"
  '';
}
