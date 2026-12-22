{ pkgs, nixosSystem, modules, packages }:
let
  evaluate = settings: (nixosSystem {
    system = pkgs.stdenv.hostPlatform.system;
    modules = [
      modules.sway-rewind
      { services.sway-rewind = settings; system.stateVersion = "26.05"; }
    ];
  }).config;
  enabled = evaluate {
    enable = true;
    retention = 3;
    fps = 2;
    quality = 18;
    output = "HEADLESS-2";
  };
  unit = enabled.systemd.user.services.sway-rewind;
in
assert !((evaluate { }).systemd.user.services ? sway-rewind);
assert unit.wantedBy == [ "sway-session.target" ] && unit.partOf == unit.wantedBy;
assert builtins.elem packages.sway-rewind enabled.environment.systemPackages;
pkgs.runCommand "sway-rewind-check" {
  nativeBuildInputs = [ pkgs.python3 pkgs.sway-unwrapped pkgs.ffmpeg-headless.bin packages.sway-rewind ];
  command = unit.serviceConfig.ExecStart;
} ''
  export HOME=$TMPDIR XDG_RUNTIME_DIR=$TMPDIR/run
  mkdir -m 700 "$XDG_RUNTIME_DIR"
  export WLR_BACKENDS=headless WLR_RENDERER=pixman WLR_LIBINPUT_NO_DEVICES=1 WLR_HEADLESS_OUTPUTS=2
  timeout 40 python ${./check.py}
  touch "$out"
''
