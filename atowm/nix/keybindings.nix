# The names and default keys of every shortcut. `session.nix` says what each one does.
{ lib, overrides ? {}, session ? false, clipboard ? false, takeAction ? false, tray ? true, waterfall ? false
, extendActions ? {}, alternatives ? _: [], option ? "programs.atowm.keybindings" }:
let
  when = enabled: keys: { inherit enabled keys; };
  # The guide stays open while its keys are down, and the arrows move through it.
  guide = keys: { inherit keys; guide = true; };
  numbers = map toString (lib.range 1 9);
  directions = { Left = "H"; Down = "J"; Up = "K"; Right = "L"; };
  defaults = {
    new = "Super+N";
    home = "Super+Shift+N";
    terminal = "Super+Enter";
    takeAction = when takeAction "Super+Shift+A";
    launcher = "Super+D";
    help = "Super+/";
    horizontal = "Super+\\";
    vertical = "Super+-";
    tab = "Super+T";
    previousTab = [ "Super+Left" "Super+[" ];
    nextTab = [ "Super+Right" "Super+]" ];
    sidebar = "Super+B";
    inbox = "Super+I";
    controls = "Super+C";
    tray = when tray "Super+Y";
    keyboard = "Super+Ctrl+Space";
    power = "Super+Shift+B";
    microphone = "Super+M";
    camera = "Super+V";
    switch = "Super+Space";
    back = "Super+Tab";
    closeWindow = "Super+Q";
    closeWorkspace = "Super+Shift+Q";
    history = "Super+R";
    recover = "Super+Shift+R";
    fullscreen = "Super+F";
    floating = "Super+Shift+Space";
    tabbed = "Super+W";
    stacking = "Super+S";
    split = "Super+E";
    focusParent = "Super+A";
    focusChild = "Super+Z";
    previousWorkspace = "Super+Up";
    nextWorkspace = "Super+Down";
    guideHold = "Super";
    workspaces = guide "Super+G";
    panes = guide "Super+P";
    tabs = guide "Super+Backtick";
    nextPage = "Super+0";
    hideNotifications = "Super+Esc";
    clipboard = when clipboard "Super+Shift+V";
    session = when session "Super+Shift+E";
  } // lib.listToAttrs (map (n: lib.nameValuePair "workspace${n}" "Super+${n}") numbers)
  // lib.concatMapAttrs (direction: key: {
    "focus${direction}" = "Super+${key}";
    "move${direction}" = "Super+Shift+${direction}";
    "resize${direction}" = "Super+Ctrl+${direction}";
  }) directions;
  actions = lib.mapAttrs (_: action: { enabled = true; guide = false; }
    // (if builtins.isAttrs action then action else { keys = action; })) (defaults // extendActions);

  # Accept a bounded vocabulary of keysyms, so an override can never become part of the configuration.
  modifiers = { super = "Super"; mod4 = "Super"; alt = "Alt"; mod1 = "Alt";
    ctrl = "Ctrl"; control = "Ctrl"; shift = "Shift"; };
  symbols = {
    Enter = "Return"; Esc = "Escape"; Backtick = "grave"; Space = "space";
    "/" = "slash"; "\\" = "backslash"; "[" = "bracketleft"; "]" = "bracketright";
    "-" = "minus"; "=" = "equal"; "," = "comma"; "." = "period"; ";" = "semicolon";
    "'" = "apostrophe"; PageUp = "Prior"; PageDown = "Next"; Backspace = "BackSpace";
  };
  names = [ "Tab" "Left" "Right" "Up" "Down" "Home" "End" "Insert" "Delete" "Print"
    "Pause" "Menu" "Scroll_Lock" "Caps_Lock" "KP_Enter" "XF86AudioMute" "XF86AudioMicMute"
    "XF86AudioLowerVolume" "XF86AudioRaiseVolume" "XF86AudioPlay" "XF86AudioNext"
    "XF86AudioPrev" "XF86AudioStop" "XF86MonBrightnessUp" "XF86MonBrightnessDown" ]
    ++ map (n: "F${toString n}") (lib.range 1 35)
    ++ lib.stringToCharacters "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789";
  aliases = lib.listToAttrs (map (key: lib.nameValuePair (lib.toLower key) key)
    (names ++ builtins.attrNames symbols))
    // lib.mapAttrs' (label: sym: lib.nameValuePair (lib.toLower sym) label) symbols
    // { "`" = "Backtick"; "−" = "-"; page_up = "PageUp"; page_down = "PageDown"; };
  parse = name: chord:
    let
      fail = throw "${option}.${name}: invalid shortcut '${chord}'";
      parts = lib.splitString "+" (lib.toLower chord);
      raw = map (s: modifiers.${s} or fail) (lib.init parts);
      mods = builtins.filter (m: builtins.elem m raw) [ "Super" "Alt" "Ctrl" "Shift" ];
      key = aliases.${lib.last parts} or fail;
      momentary = actions.${name}.guide
        || builtins.elem name [ "previousWorkspace" "nextWorkspace" "nextPage" ]
        || builtins.match "workspace[1-9]" name != null;
    in if name == "guideHold" then
      if (modifiers.${lib.toLower chord} or null) == "Super" then [ "Super" ] else fail
    else if builtins.length raw != builtins.length mods then fail
    else if momentary && !(builtins.elem "Super" mods) then
      throw "${option}.${name}: keep Super in '${chord}' for guide release"
    else if actions.${name}.guide && builtins.elem key [ "Left" "Right" "Up" "Down" "Enter" ] then fail
    else mods ++ [ key ];
  resolve = name: action:
    let
      value = overrides.${name} or action.keys;
      chords = if value == null then [] else lib.toList value;
      keys = map (parse name) chords;
    in if value == [] then throw "${option}.${name}: use null to disable"
      else builtins.deepSeq keys (if action.enabled then keys ++ lib.concatMap alternatives keys else []);
  resolved = lib.mapAttrs resolve actions;

  shortcuts = lib.concatLists (lib.mapAttrsToList (name: map (keys: { inherit name keys; })) resolved)
    ++ lib.optionals waterfall (map (chord: { name = "Waterfall"; keys = lib.splitString "+" chord; })
      (builtins.attrNames (import ../../skydive/shortcuts.nix)));
  conflicts = lib.filterAttrs (_: owners: builtins.length owners > 1)
    (lib.groupBy (shortcut: lib.concatStringsSep "+" shortcut.keys) shortcuts);
  unknown = lib.subtractLists (builtins.attrNames actions) (builtins.attrNames overrides);
  check = if unknown != [] then throw "Unknown ${option}: ${lib.concatStringsSep ", " unknown}"
    else if conflicts != {} then throw ("Conflicting ${option}: " +
      lib.concatStringsSep ", " (lib.mapAttrsToList (chord: owners:
        "${chord} (${lib.concatMapStringsSep ", " (o: o.name) owners})") conflicts))
    else true;
in assert check; {
  labels = lib.mapAttrs (_: map (lib.concatStringsSep "+")) resolved;
  # The same chords as lists of modifiers and keysyms.
  keysyms = lib.mapAttrs (_: map (map (key: symbols.${key} or key))) resolved;
}
