{ inputs }:
{ config, lib, pkgs, ... }:
let
  inherit (lib) mkDefault mkIf;
  cfg = config.programs.atowm.workstation;
  browser = mkDefault "org.qutebrowser.qutebrowser.desktop";
  asyncDirenv = config.programs.direnv-instant.enable && config.programs.direnv.enable;
  direnvHook = pkgs.writeTextDir "share/nushell/vendor/autoload/60-direnv-instant.nu" ''
    source ${config.programs.direnv-instant.package}/share/direnv-instant/nushell.nu
  '';
in {
  imports = [
    inputs.self.nixosModules.default
    inputs.determinate.nixosModules.default
    inputs.direnv-instant.nixosModules.default
    inputs.agents.nixosModules.skills
    inputs.agents.nixosModules.xs
    inputs.agents.nixosModules.t3code
    inputs.agents.nixosModules.codex-remote-control
  ];

  options.programs.atowm.workstation = {
    enable = lib.mkEnableOption "the full atowm workstation";
    user = lib.mkOption {
      type = lib.types.nonEmptyStr;
      example = "alice";
      description = "Existing normal user who receives the skills and runs xs and T3 Code.";
    };
  };

  config = lib.mkMerge [
    # The upstream module enables itself on import.
    { determinate.enable = mkDefault cfg.enable; }

    (mkIf cfg.enable {
      programs.atowm = {
        enable = mkDefault true;
        nushell.enable = mkDefault true;
        waterfall.enable = mkDefault true;
        plymouth.enable = mkDefault true;
        login.enable = mkDefault true;
        # Without a multiplexer socket direnv-instant falls back to blocking.
        kitty.extraConfig = mkIf asyncDirenv (mkDefault ''
          allow_remote_control socket-only
          listen_on unix:''${XDG_RUNTIME_DIR}/kitty-{kitty_pid}
        '');
      };
      boot = mkIf config.programs.atowm.plymouth.enable {
        consoleLogLevel = mkDefault 3;
        kernelParams = [ "systemd.show_status=error" "rd.systemd.show_status=error" ];
      };

      nix.settings = {
        experimental-features = [ "nix-command" "flakes" ];
        substituters = [ "https://cache.numtide.com" ];
        trusted-public-keys = [ "niks3.numtide.com-1:DTx8wZduET09hRmMtKdQDxNNthLQETkc/yaX7M4qK0g=" ];
      };
      programs.direnv-instant.enable = mkDefault true;
      programs.direnv.nix-direnv.enable = mkDefault true;
      # Nushell logins don't source /etc/profile.
      environment.sessionVariables.DIRENV_CONFIG = mkIf config.programs.direnv.enable "/etc/direnv";
      environment.systemPackages = [
        pkgs.git
        pkgs.qutebrowser
        config.services.codex-remote-control.package
      ] ++ lib.optional (asyncDirenv && config.programs.atowm.nushell.enable) direnvHook;
      xdg.mime.defaultApplications = {
        "text/html" = browser;
        "x-scheme-handler/http" = browser;
        "x-scheme-handler/https" = browser;
      };

      programs.skills.users.${cfg.user} = {
        defaults.targets = mkDefault [ ".agents/skills" ".codex/skills" ];
        skills = {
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
      services.xs = {
        enable = mkDefault true;
        user = mkDefault cfg.user;
      };
      services.t3code = {
        enable = mkDefault true;
        user = mkDefault cfg.user;
        openFirewall = mkDefault false;
      };

      networking.networkmanager.enable = mkDefault true;
      services.tailscale = {
        enable = mkDefault true;
        useRoutingFeatures = mkDefault "client";
        extraSetFlags = mkDefault [ "--ssh" "--accept-routes" ];
      };

      services.fwupd.enable = mkDefault true;
      services.upower.enable = mkDefault true;
      services.power-profiles-daemon.enable = mkDefault true;
      # Start monitoring even if no desktop app has queried D-Bus yet.
      systemd.services.upower = mkIf config.services.upower.enable {
        wantedBy = [ "multi-user.target" ];
      };
      systemd.services.power-profiles-daemon = mkIf config.services.power-profiles-daemon.enable {
        wantedBy = [ "graphical.target" ];
      };
      services.flatpak.enable = mkDefault true;
      security.rtkit.enable = mkDefault true;
      services.pipewire = {
        enable = mkDefault true;
        alsa.enable = mkDefault true;
        pulse.enable = mkDefault true;
      };

      services.printing = {
        enable = mkDefault true;
        webInterface = mkDefault false;
        listenAddresses = mkDefault [ ];
      };
      # CUPS ships a launcher even when the web UI is disabled.
      environment.extraSetup = mkIf (config.services.printing.enable && !config.services.printing.webInterface)
        (lib.mkBefore ''
          rm -f "$out/share/applications/cups.desktop"
        '');
    })
  ];
}
