{ pkgs, nixosSystem, modules, packages }:
let
  evaluate = settings: (nixosSystem {
    system = pkgs.stdenv.hostPlatform.system;
    modules = [
      # Both recorders can be installed next to each other.
      modules.sway-rewind
      modules.hyprland-rewind
      { services.hyprland-rewind = settings; system.stateVersion = "26.05"; }
    ];
  }).config;
  enabled = evaluate { enable = true; };
  unit = enabled.systemd.user.services.hyprland-rewind;
in
assert !((evaluate { }).systemd.user.services ? hyprland-rewind);
assert !(enabled.systemd.user.services ? sway-rewind);
assert unit.wantedBy == [ "graphical-session.target" ] && unit.partOf == unit.wantedBy;
assert unit.unitConfig.ConditionEnvironment == "HYPRLAND_INSTANCE_SIGNATURE";
assert builtins.elem packages.hyprland-rewind enabled.environment.systemPackages;
pkgs.runCommand "hyprland-rewind-check" {
  nativeBuildInputs = [ pkgs.python314 packages.hyprland-rewind ];
  command = unit.serviceConfig.ExecStart;
} ''
  export XDG_RUNTIME_DIR=''${TMPDIR}/run
  mkdir -m 700 "''${XDG_RUNTIME_DIR}"
  python -I ${./check.py} ${packages.hyprland-rewind}/lib
  [[ ''${command} == *${packages.hyprland-rewind}/bin/hyprland-rewind*record* ]]
  hyprland-rewind --help > /dev/null
  touch "''${out:?}"
''
