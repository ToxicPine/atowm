{ config, lib, pkgs, ... }:
let
  cfg = config.programs.atowm.login;
  xkb = config.services.xserver.xkb;
  wm = config.programs.atowm.enable or false;
  greeter = pkgs.callPackage ./package.nix {
    inherit (cfg) sessions;
    enableMotion = cfg.motion;
  };
in {
  options.programs.atowm.login = {
    enable = lib.mkEnableOption "the atowm graphical login screen using greetd";
    motion = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Animate the sign-in panel and the entrance to atowm.";
    };
    sessions = lib.mkOption {
      type = lib.types.listOf (lib.types.submodule {
        options = {
          name = lib.mkOption { type = lib.types.nonEmptyStr; };
          command = lib.mkOption { type = lib.types.nonEmptyListOf lib.types.str; };
        };
      });
      default = lib.optional wm {
        name = "atowm";
        command = [ "/run/current-system/sw/bin/atowm-session" ];
      } ++ lib.optional (config.programs.atowm.hyprland.enable or false) {
        name = "atowm (Hyprland)";
        command = [ "/run/current-system/sw/bin/atowm-hyprland-session" ];
      } ++ lib.optional (config.programs.sway.enable && config.programs.sway.package != null) {
        name = "Sway";
        command = [ (lib.getExe config.programs.sway.package) ];
      };
      defaultText = lib.literalMD "atowm, atowm on Hyprland, and Sway when enabled";
      description = "Ordered Wayland login commands. The first session is selected initially.";
    };
  };

  config = lib.mkIf cfg.enable {
    assertions = [{
      assertion = cfg.sessions != [ ] && lib.all (s: builtins.head s.command != "") cfg.sessions;
      message = "Enable atowm or set programs.atowm.login.sessions to a list of Wayland sessions.";
    }];
    services.greetd = {
      enable = true;
      settings.default_session.command = lib.getExe greeter;
    };
    hardware.graphics.enable = lib.mkDefault true;
    systemd.services.greetd = {
      # Cage can start as soon as Plymouth releases the seat. Type=idle
      # can leave a blank VT for five seconds while unrelated jobs run.
      serviceConfig.Type = lib.mkForce "exec";
      environment = {
        XKB_DEFAULT_LAYOUT = xkb.layout;
        XKB_DEFAULT_MODEL = xkb.model;
        XKB_DEFAULT_VARIANT = xkb.variant;
        XKB_DEFAULT_OPTIONS = xkb.options;
      };
    };
    fonts.packages = [ pkgs.orbitron pkgs.jetbrains-mono pkgs.dejavu_fonts ];

    # Keep the last frame until the next DRM client takes over. Plymouth
    # still exits normally, so a failed login manager cannot stall boot.
    systemd.services.plymouth-quit = lib.mkIf config.boot.plymouth.enable {
      serviceConfig.ExecStart = [
        ""
        "-${config.boot.plymouth.package}/bin/plymouth quit --retain-splash"
      ];
    };
  };
}
