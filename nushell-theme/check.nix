{ pkgs, nixosSystem, modules, theme }:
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
  shell = evaluate modules.nushell { nushell = { enable = true; kittyTheme = false; }; };
  both = evaluate modules.default { enable = true; nushell.enable = true; };
  sharing = evaluate modules.wm { enable = true; waterfall.enable = true; };
  waterfall = pkgs.callPackage ../skydive/package.nix { };
in
assert !(builtins.elem waterfall wm.environment.systemPackages);
assert wm.programs.atowm.statusItems == [ ] && wm.programs.atowm.extraSwayConfig == "";
assert sharing.programs.atowm.statusItems == [ "waterfall" ];
assert builtins.elem waterfall sharing.environment.systemPackages;
assert wm.programs.sway.enable && wm.users.defaultUserShell == pkgs.bashInteractive;
assert builtins.elem pkgs.kitty wm.environment.systemPackages;
assert !(builtins.elem pkgs.foot wm.programs.sway.extraPackages);
assert !shell.programs.sway.enable && shell.users.users.example.shell == pkgs.nushell;
assert !(shell.environment.etc ? "xdg/kitty/kitty.conf");
assert both.programs.sway.enable && both.users.defaultUserShell == pkgs.nushell;
assert both.users.users.root.shell == pkgs.bashInteractive;
assert both.users.users.custom.shell == pkgs.bashInteractive;
assert builtins.elem pkgs.nushell both.environment.shells;
assert builtins.elem theme both.environment.systemPackages;
assert builtins.elem "/share/nushell" both.environment.pathsToLink;
pkgs.runCommand "atowm-nushell-test" {
  nativeBuildInputs = [ pkgs.nushell pkgs.kitty ];
} ''
  export HOME="$TMPDIR/home" TERM=xterm-256color XDG_DATA_DIRS=${theme}/share LANG=C.UTF-8
  mkdir -p "$HOME/.config/nushell"
  touch "$HOME/.config/nushell/"{env,config}.nu
  unset NO_COLOR LS_COLORS
  kitty +runpy '
from kitty.config import load_config
errors = []
options = load_config("${both.environment.etc."xdg/kitty/kitty.conf".source}", accumulate_bad_lines=errors)
assert not errors, errors
assert options.font_size == 11
assert options.background != options.foreground
'
  nu --no-history --login -e 'source ${./tests/theme.nu}; exit' </dev/null
  test -e "$HOME/theme-ok"
  LS_COLORS=custom nu --no-history -e 'use std/assert; assert equal $env.LS_COLORS custom; exit' </dev/null
  NO_COLOR=1 nu --no-history -e 'use std/assert; assert ($env.LS_COLORS? == null); exit' </dev/null
  touch "$out"
''
