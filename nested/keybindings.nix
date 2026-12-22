{ lib, overrides ? {}, takeAction ? false }:
import ../atowm/keybindings.nix {
  inherit lib overrides takeAction;
  option = "nested.keybindings";

  # The host manages input layouts. Session exit closes only this window.
  extendActions = defaults: {
    keyboard = defaults.keyboard // { enabled = false; };
    session = { keys = "Super+Shift+E"; command = "exit"; repeat = true; };
    nestedFullscreen = { keys = "Super+Shift+F"; command = "atowm_nested_fullscreen"; };
  };

  # Hosts can reserve Super chords. Generate fallbacks before checking conflicts.
  alternatives = keys:
    lib.optional (builtins.head keys == "Super" && builtins.length keys > 1
      && !(builtins.elem "Alt" keys)) ([ "Super" "Alt" ] ++ builtins.tail keys);
}
