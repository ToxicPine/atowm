{ pkgs, nixosSystem, modules, packages }:
let
  evaluate = settings: (nixosSystem {
    system = pkgs.stdenv.hostPlatform.system;
    modules = [
      modules.hyprland-rewind
      { services.hyprland-rewind = settings; system.stateVersion = "26.05"; }
    ];
  }).config;
  settings = {
    enable = true;
    retention = 3;
    maxSizeMiB = 128;
    fps = 2;
    quality = 18;
    output = "DP-1";
  };
  enabled = evaluate settings;
  audio = evaluate (settings // { systemAudio = true; });
  unit = enabled.systemd.user.services.hyprland-rewind;
in
assert !((evaluate { }).systemd.user.services ? hyprland-rewind);
assert unit.wantedBy == [ "graphical-session.target" ] && unit.partOf == unit.wantedBy;
assert unit.unitConfig.ConditionEnvironment == "HYPRLAND_INSTANCE_SIGNATURE";
assert builtins.elem packages.hyprland-rewind enabled.environment.systemPackages;
pkgs.runCommand "hyprland-rewind-check" {
  nativeBuildInputs = [
    (pkgs.python314.withPackages (p: [ p.av ])) pkgs.dbus pkgs.ffmpeg-headless.bin packages.hyprland-rewind
  ];
  command = unit.serviceConfig.ExecStart;
  audioCommand = audio.systemd.user.services.hyprland-rewind.serviceConfig.ExecStart;
} ''
  export HOME=''${TMPDIR} XDG_RUNTIME_DIR=''${TMPDIR}/run
  mkdir -m 700 "''${XDG_RUNTIME_DIR}"
  python -I ${./check_codec.py} ${packages.hyprland-rewind}/lib
  python -I ${./check_windows.py} ${packages.hyprland-rewind}/lib
  PATH=${pkgs.pipewire}/bin:${pkgs.wireplumber}/bin:''${PATH} \
    dbus-run-session --config-file=${pkgs.dbus}/share/dbus-1/session.conf -- \
      timeout 90 python -I ${./check_recording.py} ${packages.hyprland-rewind}/lib
  touch "''${out:?}"
''
