{ lib }:
let
  resolve = args: import ../nix/keybindings.nix ({ inherit lib; } // args);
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
in
# What the shell prints, and what the compositor reads.
assert default.labels.nextTab == [ "Super+Right" "Super+]" ];
assert default.keysyms.nextTab == [ [ "Super" "Right" ] [ "Super" "bracketright" ] ];
assert default.labels.tray == [ "Super+Y" ] && (resolve { tray = false; }).labels.tray == [];
assert default.labels.takeAction == [] && custom.labels.takeAction == [ "Super+Shift+A" ];
assert (resolve { overrides.takeAction = "Super+D"; }).labels.takeAction == [];
assert default.labels.clipboard == [] && default.labels.session == [];
assert custom.labels.clipboard == [ "Super+Shift+V" ] && custom.labels.session == [ "Super+Shift+P" ];
assert (resolve { session = true; overrides.session = null; }).labels.session == [];
assert custom.labels.launcher == [ "Alt+F2" "Super+Ctrl+D" ];
assert custom.labels.history == [] && custom.labels.guideHold == [] && custom.labels.panes == [ "Super+U" ];
assert nested.labels.launcher == [ "Super+Y" "Super+Alt+Y" ];
assert nested.labels.session == [ "Super+Shift+E" "Super+Alt+Shift+E" ];
assert nested.labels.guideHold == [ "Super" ] && nested.labels.keyboard == [];
assert !(default.labels ? nestedFullscreen) && nested.labels ? nestedFullscreen;
assert valid { overrides.launcher = "Super+Shift+V"; };
assert valid { overrides = { history = null; launcher = "Super+R"; }; };
assert !(valid { clipboard = true; overrides.launcher = "Super+Shift+V"; });
assert !(valid { waterfall = true; overrides.launcher = "Super+Shift+X"; });
assert !(valid { waterfall = true; overrides.launcher = "Super+Shift+,"; });
assert lib.all (overrides: !(builtins.tryEval (resolveNested overrides)).success) [
  { launcher = "Alt+Super+C"; }
  { nestedFullscreen = "Super+F"; }
  { fullscreen = "Super+Alt+Shift+F"; }
];
assert lib.all (overrides: !(valid { inherit overrides; })) [
  { launchre = "Super+Y"; }
  { nestedFullscreen = "F11"; }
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
