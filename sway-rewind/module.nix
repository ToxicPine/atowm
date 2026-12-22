{ config, lib, pkgs, utils, ... }:
let
  cfg = config.services.sway-rewind;
  package = pkgs.callPackage ./package.nix { };
in {
  options.services.sway-rewind = {
    enable = lib.mkEnableOption "rolling window and desktop event capture in Sway sessions";
    retention = lib.mkOption {
      type = lib.types.ints.positive;
      default = 1800;
      description = "Seconds of screen history to retain, rounded up to whole segments.";
    };
    maxSizeMiB = lib.mkOption {
      type = lib.types.ints.positive;
      default = 4096;
      description = "Rolling MKV budget in MiB. The newest clip is always kept.";
    };
    fps = lib.mkOption {
      type = lib.types.ints.positive;
      default = 1;
      description = "Target number of frames captured per second.";
    };
    quality = lib.mkOption {
      type = lib.types.ints.between 0 51;
      default = 23;
      description = "Zero preserves all captured pixels. Values 1–51 progressively reduce detail in detected motion.";
    };
    systemAudio = lib.mkEnableOption "recording playback from the default PipeWire sink";
    output = lib.mkOption {
      type = lib.types.nullOr lib.types.nonEmptyStr;
      default = null;
      example = "eDP-1";
      description = "Capture whole visible windows assigned to this Sway output, or null for all outputs. Desktop events and audio remain session-wide.";
    };
  };

  config = lib.mkIf cfg.enable {
    environment.systemPackages = [ package ];
    systemd.user.services.sway-rewind = {
      description = "Rolling window capture for Sway";
      wantedBy = [ "sway-session.target" ];
      partOf = [ "sway-session.target" ];
      serviceConfig = {
        ExecStart = utils.escapeSystemdExecArgs ([
          (lib.getExe package) "record"
          "--retention" cfg.retention "--max-size-mib" cfg.maxSizeMiB
          "--fps" cfg.fps "--quality" cfg.quality
        ] ++ lib.optionals (cfg.output != null) [ "--output" cfg.output ]
          ++ lib.optional cfg.systemAudio "--system-audio");
        KillMode = "mixed"; # Let the recorder finish its open clip before stopping its children.
        Restart = "on-failure";
        RestartSec = 5;
      };
    };
  };
}
