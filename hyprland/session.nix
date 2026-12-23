# The compositor's configuration, in Hyprland's Lua. Shortcuts come from the shared catalogue.
{ lib, labels, plugin, shell, prepare ? "", nested ? false, extraConfig ? "" }:
let
  toLua = lib.generators.toLua { multiline = false; };
  event = name: "hl.dsp.event(${toLua "atowm ${name}"})";
  bind = options: dispatch: { inherit dispatch options; };
  once = bind { };
  repeat = bind { repeating = true; };
  # The layout plugin does these itself. The function looks it up when the key is pressed.
  layout = words: "function() return hl.plugin.atowm.run(${toLua words}) end";
  directions = lib.genAttrs [ "Left" "Right" "Up" "Down" ] lib.toLower;

  actions = {
    new = once (event "new");
    home = once (event "home");
    terminal = once (event "terminal");
    horizontal = once (event "horizontal");
    vertical = once (event "vertical");
    tab = once (event "tab");
    launcher = once (event "apps");
    takeAction = once (event "take-action");
    switch = once (event "switch");
    back = once (event "back");
    history = once (event "history");
    closeWorkspace = once (event "close-workspace");
    previousWorkspace = repeat (event "workspace-previous");
    nextWorkspace = repeat (event "workspace-next");
    workspaces = once (event "workspaces");
    nextPage = once (event "0");
    previousTab = repeat (event "previous-tab");
    nextTab = repeat (event "next-tab");
    panes = once (event "panes");
    tabs = once (event "tabs");
    recover = once (event "recover");
    sidebar = once (event "sidebar");
    inbox = once (event "inbox");
    hideNotifications = once (event "hide-notifications");
    controls = once (event "controls");
    keyboard = once (event "keyboard");
    power = once (event "power");
    microphone = once (event "microphone");
    clipboard = once (event "clipboard");
    tray = once (event "tray");
    camera = once (event "camera");
    session = once (event "session");
    help = once (event "help");
    closeWindow = once (layout "kill");
    fullscreen = once "hl.dsp.window.fullscreen()";
    floating = once "hl.dsp.window.float({ action = \"toggle\" })";
    tabbed = once (layout "layout tabbed");
    stacking = once (layout "layout stacking");
    split = once (layout "layout toggle split");
    focusParent = repeat (layout "focus parent");
    focusChild = repeat (layout "focus child");
    resizeLeft = repeat (layout "resize shrink width");
    resizeRight = repeat (layout "resize grow width");
    resizeUp = repeat (layout "resize shrink height");
    resizeDown = repeat (layout "resize grow height");
  } // lib.listToAttrs (map (n: lib.nameValuePair "workspace${n}" (once (event n)))
    (map toString (lib.range 1 9)))
  // lib.concatMapAttrs (name: direction: {
    "focus${name}" = repeat (layout "focus ${direction}");
    "move${name}" = repeat (layout "move ${direction}");
  }) directions
  // lib.optionalAttrs nested {
    session = once "hl.dsp.exit()";
    nestedFullscreen = once (layout "host fullscreen");
  };

  # A crash must not leave the desktop without its bars. The compositor runs this shell, so once
  # the parent is gone there is nothing left to restart for.
  start = "${prepare}until ${shell}; do kill -0 $PPID || exit; sleep 1; done";

  names = {
    Super = "SUPER"; Alt = "ALT"; Ctrl = "CTRL"; Shift = "SHIFT";
    Enter = "Return"; Esc = "Escape"; Backtick = "grave"; Space = "space";
    "/" = "slash"; "\\" = "backslash"; "[" = "bracketleft"; "]" = "bracketright";
    "-" = "minus"; "=" = "equal"; "," = "comma"; "." = "period"; ";" = "semicolon";
    "'" = "apostrophe"; PageUp = "Prior"; PageDown = "Next"; Backspace = "BackSpace";
  };
  chord = label: lib.concatMapStringsSep " + " (key: names.${key} or key) (lib.splitString "+" label);
  line = keys: { dispatch, options }: "hl.bind(${toLua keys}, ${dispatch}, ${toLua options})";
  shortcuts = lib.concatLists (lib.mapAttrsToList (name: action:
    map (label: line (chord label) action) (labels.${name} or [ ])) actions);

  # Holding Super shows the workspace numbers. Letting go always reaches the shell, even after
  # another shortcut, because it also ends browsing.
  super = [
    (line "SUPER + SUPER_L" { dispatch = event "super-release";
      options = { release = true; transparent = true; non_consuming = true; ignore_mods = true; }; })
  ] ++ lib.optional (labels.guideHold or [ ] != [ ]) (line "SUPER_L" {
    dispatch = event "super-hold";
    options = { long_press = true; non_consuming = true; ignore_mods = true; };
  });
in ''
  hl.plugin.load(${toLua plugin})
  hl.config({
    general = { layout = "atowm" },
    input = { follow_mouse = 0 },
    misc = {
      disable_hyprland_logo = true,
      disable_splash_rendering = true,
      -- The shell opens windows for every workspace, not for the one it started on.
      initial_workspace_tracking = 0,
    },
    ecosystem = { no_update_news = true, no_donation_nag = true },
    xwayland = { enabled = false },
  })
  -- Dialogs dim the desktop themselves, and the bars never move.
  hl.layer_rule({ match = { namespace = "^(wallpaper|backdrop|bar|sidebar|sidebar-edge|prompt|previews|guide)$" }, no_anim = true })
  -- Some applications restore a maximized window, which would cover the tiles beside it.
  hl.window_rule({ match = { class = ".*" }, suppress_event = "maximize" })
  hl.monitor({ output = "", mode = "preferred", position = "auto", scale = "auto" })
  hl.bind("SUPER + mouse:272", hl.dsp.window.drag(), { mouse = true })
  hl.bind("SUPER + mouse:273", hl.dsp.window.resize(), { mouse = true })
  ${lib.concatStringsSep "\n" (shortcuts ++ super)}
  hl.on("hyprland.start", function() hl.exec_cmd(${toLua start}) end)
  ${extraConfig}
''
