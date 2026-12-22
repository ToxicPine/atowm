# Resolve once, before either Sway or the shell sees a shortcut.
{ lib, overrides ? {}, nested ? false, session ? false, clipboard ? false, takeAction ? false, waterfall ? false }:
let
  bind = keys: command: { inherit keys command; };
  action = keys: name: bind keys "nop atowm-${name}";
  repeat = binding: binding // { repeat = true; };
  guide = keys: name: (action keys name) // { guide = true; };
  digits = map toString (lib.range 1 9);
  directions = { Left = "h"; Down = "j"; Up = "k"; Right = "l"; };
  resize = {
    Left = "shrink width"; Right = "grow width";
    Up = "shrink height"; Down = "grow height";
  };
  actions = {
    new = action "Super+N" "new";
    home = action "Super+Shift+N" "home";
    terminal = action "Super+Enter" "terminal";
    takeAction = (action "Super+Shift+A" "take-action") // { enabled = takeAction; };
    launcher = action "Super+D" "apps";
    help = action "Super+/" "help";
    horizontal = action "Super+\\" "horizontal";
    vertical = action "Super+-" "vertical";
    tab = action "Super+T" "tab";
    previousTab = repeat (action [ "Super+Left" "Super+[" ] "previous-tab");
    nextTab = repeat (action [ "Super+Right" "Super+]" ] "next-tab");
    sidebar = action "Super+B" "sidebar";
    inbox = action "Super+I" "inbox";
    controls = action "Super+C" "controls";
    keyboard = (action "Super+Ctrl+Space" "keyboard") // { enabled = !nested; };
    power = action "Super+Shift+B" "power";
    microphone = action "Super+M" "microphone";
    camera = action "Super+V" "camera";
    switch = action "Super+Space" "switch";
    back = action "Super+Tab" "back";
    closeWindow = bind "Super+Q" "kill";
    closeWorkspace = action "Super+Shift+Q" "close-workspace";
    history = action "Super+R" "history";
    recover = action "Super+Shift+R" "recover";
    fullscreen = bind "Super+F" "fullscreen toggle";
    floating = bind "Super+Shift+Space" "floating toggle";
    tabbed = bind "Super+W" "layout tabbed";
    stacking = bind "Super+S" "layout stacking";
    split = bind "Super+E" "layout toggle split";
    focusParent = repeat (bind "Super+A" "focus parent");
    focusChild = repeat (bind "Super+Z" "focus child");
    previousWorkspace = repeat (action "Super+Up" "workspace-previous");
    nextWorkspace = repeat (action "Super+Down" "workspace-next");
    guideHold = repeat (action "Super" "super-hold");
    workspaces = guide "Super+G" "workspaces";
    panes = guide "Super+P" "panes";
    tabs = guide "Super+Backtick" "tabs";
    nextPage = action "Super+0" "0";
    hideNotifications = action "Super+Esc" "hide-notifications";
    clipboard = (action "Super+Shift+V" "clipboard") // { enabled = clipboard; };
    session = (bind "Super+Shift+E" (if nested then "exit" else "nop atowm-session")) // {
      enabled = nested || session;
      repeat = nested;
    };
  } // lib.genAttrs (map (n: "workspace${n}") digits) (name:
    let n = lib.removePrefix "workspace" name; in action "Super+${n}" n
  ) // lib.concatMapAttrs (dir: key: {
    "focus${dir}" = repeat (bind "Super+${key}" "focus ${lib.toLower dir}");
    "move${dir}" = repeat (bind "Super+Shift+${dir}" "move ${lib.toLower dir}");
    "resize${dir}" = repeat (bind "Super+Ctrl+${dir}" "resize ${resize.${dir}} 24 px or 3 ppt");
  }) directions;

  # Accept a bounded vocabulary of keysyms. No user-supplied Sway fragments.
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
  swayKey = key: ({ Super = "Mod4"; Alt = "Mod1"; } // symbols).${key} or
    (if builtins.stringLength key == 1 then lib.toLower key else key);
  parse = name: chord:
    let
      fail = throw "programs.atowm.keybindings.${name}: invalid shortcut '${chord}'";
      parts = lib.splitString "+" (lib.toLower chord);
      raw = map (s: modifiers.${s} or fail) (lib.init parts);
      mods = builtins.filter (m: builtins.elem m raw) [ "Super" "Alt" "Ctrl" "Shift" ];
      key = aliases.${lib.last parts} or fail;
      momentary = actions.${name}.guide or false
        || builtins.elem name [ "previousWorkspace" "nextWorkspace" "nextPage" ]
        || builtins.match "workspace[1-9]" name != null;
    in if name == "guideHold" then
      if (modifiers.${lib.toLower chord} or null) == "Super" then [ "Super" ] else fail
    else if builtins.length raw != builtins.length mods then fail
    else if momentary && !(builtins.elem "Super" mods) then
      throw "programs.atowm.keybindings.${name}: keep Super in '${chord}' for guide release"
    else if actions.${name}.guide or false && builtins.elem key [ "Left" "Right" "Up" "Down" "Enter" ] then fail
    else mods ++ [ key ];
  alternatives = keys:
    lib.optional (nested && builtins.head keys == "Super" && builtins.length keys > 1
      && !(builtins.elem "Alt" keys)) ([ "Super" "Alt" ] ++ builtins.tail keys);
  resolve = name: spec:
    let
      value = overrides.${name} or spec.keys;
      chords = if value == null then [] else lib.toList value;
      keys = map (parse name) chords;
    in if value == [] then throw "programs.atowm.keybindings.${name}: use null to disable"
      else builtins.deepSeq keys (if spec.enabled or true then keys ++ lib.concatMap alternatives keys else []);
  resolved = lib.mapAttrs resolve actions;
  entry = name: spec: keys: {
    inherit name;
    chord = lib.concatMapStringsSep "+" swayKey keys;
    command = spec.command;
    flags = lib.optionalString (!(spec.repeat or false)) "--no-repeat ";
  };
  # Explicit multi-key chords must precede the single-key fallback in Sway.
  navigation = lib.concatLists (lib.mapAttrsToList (name: spec:
    lib.optionals (spec.guide or false) (lib.concatMap (keys:
      map (key: entry name {
        repeat = key != "Enter";
        command = "nop atowm-guide-" + (if key == "Enter" then "accept"
          else if builtins.elem key [ "Up" "Left" ] then "previous" else "next");
      } (keys ++ [ key ])) [ "Left" "Up" "Right" "Down" "Enter" ]) resolved.${name})
  ) actions);
  bindings = navigation ++ lib.concatLists (lib.mapAttrsToList (name: spec:
    map (entry name spec) resolved.${name}) actions);
  grouped = lib.groupBy (binding: binding.chord) (bindings ++ lib.optionals waterfall
    (map (chord: { name = "Waterfall"; inherit chord; }) (builtins.attrNames (import ../skydive/shortcuts.nix))));
  conflicts = lib.filterAttrs (_: owners: builtins.length owners > 1) grouped;
  unknown = lib.subtractLists (builtins.attrNames actions) (builtins.attrNames overrides);
  check = if unknown != [] then throw "Unknown programs.atowm.keybindings: ${lib.concatStringsSep ", " unknown}"
    else if conflicts != {} then throw ("Conflicting programs.atowm.keybindings: " +
      lib.concatStringsSep ", " (lib.mapAttrsToList (chord: owners:
        "${chord} (${lib.concatMapStringsSep ", " (o: o.name) owners})") conflicts))
    else true;
in assert check; {
  sway = lib.concatMapStrings (b: "bindsym ${b.flags}${b.chord} ${b.command}\n") bindings
    # Release also completes quick workspace steps when bare hold is disabled.
    + "bindsym --release Mod4 nop atowm-super-release\n";
  labels = lib.mapAttrs (_: map (lib.concatStringsSep "+")) resolved;
}
