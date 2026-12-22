{ lib }:
let
  resolve = args: import ../keybindings.nix ({ inherit lib; } // args);
  resolveNested = overrides: import ../../nested/keybindings.nix { inherit lib overrides; };
  valid = args: (builtins.tryEval (builtins.deepSeq (resolve args) true)).success;
  default = resolve {};
  custom = resolve {
    clipboard = true;
    takeAction = true;
    session = true;
    overrides = {
      session = "shift+Mod4+P";
      launcher = [ "Alt+F2" "Ctrl+Super+D" ];
      history = null;
      previousTab = "Super+Left";
      guideHold = null;
      panes = "Super+U";
    };
  };
  nested = resolveNested { launcher = "Super+Y"; tray = null; };
  has = config: line: builtins.elem line (lib.splitString "\n" config.sway);
in
assert has default "bindsym --no-repeat Mod4+Ctrl+space nop atowm-keyboard";
assert nested.labels.keyboard == [];
assert default.labels.tray == [ "Super+Y" ] && (resolve { tray = false; }).labels.tray == [];
assert has default "bindsym Mod4 nop atowm-super-hold";
assert has default "bindsym --release Mod4 nop atowm-super-release";
assert has default "bindsym --no-repeat Mod4+d nop atowm-apps";
assert has default "bindsym Mod4+bracketleft nop atowm-previous-tab";
assert has default "bindsym Mod4+h focus left";
assert has default "bindsym Mod4+Ctrl+Down resize grow height 24 px or 3 ppt";
assert default.labels.takeAction == [];
assert has custom "bindsym --no-repeat Mod4+Shift+a nop atowm-take-action";
assert (resolve { overrides.takeAction = "Super+D"; }).labels.takeAction == [];
assert default.labels.clipboard == [] && default.labels.session == [];
assert has custom "bindsym --no-repeat Mod4+Shift+v nop atowm-clipboard";
assert has custom "bindsym --no-repeat Mod4+Shift+p nop atowm-session";
assert !(lib.hasInfix "atowm-session" (resolve { session = true; overrides.session = null; }).sway);
assert !(lib.hasInfix "atowm-session" nested.sway);
assert custom.labels.session == [ "Super+Shift+P" ];
assert has custom "bindsym --no-repeat Mod1+F2 nop atowm-apps";
assert has custom "bindsym --no-repeat Mod4+Ctrl+d nop atowm-apps";
assert custom.labels.launcher == [ "Alt+F2" "Super+Ctrl+D" ];
assert custom.labels.previousTab == [ "Super+Left" ];
assert custom.labels.history == [] && custom.labels.guideHold == [];
assert !(lib.any (s: lib.hasInfix s custom.sway)
  [ "atowm-history" "atowm-super-hold" "Mod4+bracketleft" "Mod4+p+" "Mod4+d " ]);
assert has custom "bindsym --release Mod4 nop atowm-super-release";
assert has custom "bindsym Mod4+u+Up nop atowm-guide-previous";
assert has custom "bindsym --no-repeat Mod4+u+Return nop atowm-guide-accept";
assert nested.labels.launcher == [ "Super+Y" "Super+Alt+Y" ];
assert has nested "bindsym --no-repeat Mod4+Mod1+y nop atowm-apps";
assert has nested "bindsym Mod4+Mod1+Shift+e exit";
assert has nested "bindsym Mod4+Mod1+grave+Right nop atowm-guide-next";
assert !(lib.hasInfix "Mod4+Mod1 nop" nested.sway);
assert valid { overrides.launcher = "Super+Shift+V"; };
assert valid { overrides = { history = null; launcher = "Super+R"; }; };
assert !(valid { clipboard = true; overrides.launcher = "Super+Shift+V"; });
assert !(valid { waterfall = true; overrides.launcher = "Super+Shift+X"; });
assert !(valid { overrides.nestedFullscreen = "F11"; });
assert !(default.labels ? nestedFullscreen);
assert has nested "bindsym --no-repeat Mod4+Shift+f atowm_nested_fullscreen";
assert lib.all (overrides: !(builtins.tryEval (resolveNested overrides)).success) [
  { launcher = "Alt+Super+C"; }
  { nestedFullscreen = "Super+F"; }
  { fullscreen = "Super+Alt+Shift+F"; }
];
assert lib.all (overrides: !(valid { inherit overrides; })) [
  { launchre = "Super+Y"; }
  { launcher = "Mod4+Return"; }
  { launcher = "shift+super+Q"; }
  { launcher = "SUPER+Slash"; }
  { launcher = [ "Ctrl+Alt+K" "Mod1+Control+k" ]; }
  { launcher = "Super+Mod4+X"; }
  { launcher = "Super+Bogus"; }
  { launcher = "Super+x; exit"; }
  { launcher = []; }
  { panes = "Alt+P"; }
  { workspace1 = "Alt+1"; }
  { workspaces = "Super+Enter"; terminal = null; }
  { guideHold = "Ctrl"; }
];
true
