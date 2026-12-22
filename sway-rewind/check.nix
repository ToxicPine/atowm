{ pkgs, nixosSystem, modules, packages }:
let
  evaluate = settings: (nixosSystem {
    system = pkgs.stdenv.hostPlatform.system;
    modules = [
      modules.sway-rewind
      { services.sway-rewind = settings; system.stateVersion = "26.05"; }
    ];
  }).config;
  settings = {
    enable = true;
    retention = 3;
    maxSizeMiB = 128;
    fps = 2;
    quality = 18;
    output = "HEADLESS-2";
  };
  enabled = evaluate settings;
  audio = evaluate (settings // { systemAudio = true; });
  unit = enabled.systemd.user.services.sway-rewind;
in
assert !((evaluate { }).systemd.user.services ? sway-rewind);
assert unit.wantedBy == [ "sway-session.target" ] && unit.partOf == unit.wantedBy;
assert builtins.elem packages.sway-rewind enabled.environment.systemPackages;
pkgs.runCommand "sway-rewind-check" {
  nativeBuildInputs = [
    (pkgs.python314.withPackages (p: [ p.av ])) pkgs.foot pkgs.dbus pkgs.sway-unwrapped
    pkgs.ffmpeg-headless.bin pkgs.grim packages.sway-rewind
  ];
  FONTCONFIG_FILE = pkgs.makeFontsConf { fontDirectories = [ pkgs.dejavu_fonts ]; };
  command = unit.serviceConfig.ExecStart;
  audioCommand = audio.systemd.user.services.sway-rewind.serviceConfig.ExecStart;
} ''
  export HOME=''${TMPDIR} XDG_RUNTIME_DIR=''${TMPDIR}/run
  mkdir -m 700 "''${XDG_RUNTIME_DIR}"
  python -I ${./check_codec.py} ${packages.sway-rewind}/lib
  export WLR_BACKENDS=headless WLR_RENDERER=pixman WLR_LIBINPUT_NO_DEVICES=1 WLR_HEADLESS_OUTPUTS=2
  PATH=${pkgs.pipewire}/bin:${pkgs.wireplumber}/bin:''${PATH} \
    dbus-run-session --config-file=${pkgs.dbus}/share/dbus-1/session.conf -- \
      timeout 60 python -I ${./check.py} ${packages.sway-rewind}/lib
  touch "''${out:?}"
''
