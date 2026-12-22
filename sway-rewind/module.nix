{ config, lib, pkgs, utils, ... }:
let
  cfg = config.services.sway-rewind;
  package = pkgs.callPackage ./package.nix { };
in {
  options.services.sway-rewind = {
    enable = lib.mkEnableOption "rolling screen capture in Sway sessions";
    retention = lib.mkOption {
      type = lib.types.ints.positive;
      default = 1800;
      description = "Seconds of screen history to retain, rounded up to whole segments.";
    };
    fps = lib.mkOption {
      type = lib.types.ints.positive;
      default = 1;
      description = "Target number of frames captured per second.";
    };
    quality = lib.mkOption {
      type = lib.types.ints.between 0 51;
      default = 23;
      description = "H.264 constant rate factor. Lower values improve quality and increase size.";
    };
    systemAudio = lib.mkEnableOption "recording playback from the default PipeWire sink";
    output = lib.mkOption {
      type = lib.types.nullOr lib.types.nonEmptyStr;
      default = null;
      example = "eDP-1";
      description = "Sway output to record, or null for all outputs together.";
    };
  };

  config = lib.mkIf cfg.enable {
    environment.systemPackages = [ package ];
    systemd.user.services.sway-rewind = {
      description = "Rolling screen capture for Sway";
      wantedBy = [ "sway-session.target" ];
      partOf = [ "sway-session.target" ];
      serviceConfig = {
        ExecStart = utils.escapeSystemdExecArgs ([
          (lib.getExe package) "record"
          "--retention" cfg.retention "--fps" cfg.fps "--quality" cfg.quality
        ] ++ lib.optionals (cfg.output != null) [ "--output" cfg.output ]
          ++ lib.optional cfg.systemAudio "--system-audio");
        Restart = "on-failure";
        RestartSec = 5;
      };
    };
  };
}
