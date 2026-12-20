{ pkgs, nixosSystem, modules }:
let
  evaluate = module: settings: (nixosSystem {
    system = pkgs.stdenv.hostPlatform.system;
    modules = [
      module
      {
        system.stateVersion = "26.05";
        programs.atowm = settings;
        users.users.example.isNormalUser = true;
        users.users.custom = {
          isNormalUser = true;
          shell = pkgs.bashInteractive;
        };
      }
    ];
  }).config;
  wm = evaluate modules.wm { enable = true; };
  shell = evaluate modules.nushell { nushell = { enable = true; footTheme = false; }; };
  both = evaluate modules.default { enable = true; nushell.enable = true; };
  sharing = evaluate modules.wm { enable = true; waterfall.enable = true; };
  waterfall = pkgs.callPackage ./waterfall.nix { };
  theme = pkgs.callPackage ./theme.nix { };
in
assert !(builtins.elem waterfall wm.environment.systemPackages);
assert wm.programs.atowm.statusItems == [ ] && wm.programs.atowm.extraSwayConfig == "";
assert sharing.programs.atowm.statusItems == [ "waterfall" ];
assert builtins.elem waterfall sharing.environment.systemPackages;
assert wm.programs.sway.enable && wm.users.defaultUserShell == pkgs.bashInteractive;
assert !shell.programs.sway.enable && shell.users.users.example.shell == pkgs.nushell;
assert !(shell.environment.etc ? "xdg/foot/foot.ini");
assert both.programs.sway.enable && both.users.defaultUserShell == pkgs.nushell;
assert both.users.users.root.shell == pkgs.bashInteractive;
assert both.users.users.custom.shell == pkgs.bashInteractive;
assert builtins.elem pkgs.nushell both.environment.shells;
assert builtins.elem theme both.environment.systemPackages;
assert builtins.elem "/share/nushell" both.environment.pathsToLink;
pkgs.runCommand "atowm-nushell-test" {
  nativeBuildInputs = [ pkgs.nushell pkgs.foot ];
} ''
  export HOME="$TMPDIR/home" TERM=xterm-256color XDG_DATA_DIRS=${theme}/share LANG=C.UTF-8
  mkdir -p "$HOME/.config/nushell"
  touch "$HOME/.config/nushell/"{env,config}.nu
  unset NO_COLOR LS_COLORS
  foot --check-config --config=${both.environment.etc."xdg/foot/foot.ini".source}
  nu --no-history --login -e 'source ${../tests/theme.nu}; exit' </dev/null
  test -e "$HOME/theme-ok"
  LS_COLORS=custom nu --no-history -e 'use std/assert; assert equal $env.LS_COLORS custom; exit' </dev/null
  NO_COLOR=1 nu --no-history -e 'use std/assert; assert ($env.LS_COLORS? == null); exit' </dev/null
  touch "$out"
''
