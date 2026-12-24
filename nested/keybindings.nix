{ lib, overrides ? {}, takeAction ? false }:
import ../atowm/nix/keybindings.nix {
  inherit lib overrides takeAction;
  option = "nested.keybindings";

  # The host manages input layouts. Session exit closes only this window.
  extendActions = {
    keyboard = { enabled = false; keys = "Super+Ctrl+Space"; };
    session = "Super+Shift+E";
    nestedFullscreen = "Super+Shift+F";
  };

  # Hosts can reserve Super chords. Generate fallbacks before checking conflicts.
  alternatives = keys:
    lib.optional (builtins.head keys == "Super" && builtins.length keys > 1
      && !(builtins.elem "Alt" keys)) ([ "Super" "Alt" ] ++ builtins.tail keys);
}
