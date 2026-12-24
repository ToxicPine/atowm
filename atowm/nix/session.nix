# The compositor's configuration, in Hyprland's Lua. Shortcuts come from the shared catalogue.
{ lib, keysyms, plugin, shell, prepare ? "", nested ? false, extraConfig ? "" }:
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

  chord = keys: lib.concatStringsSep " + " (map lib.toUpper (lib.init keys) ++ [ (lib.last keys) ]);
  line = keys: { dispatch, options }: "hl.bind(${toLua keys}, ${dispatch}, ${toLua options})";
  # Holding Super alone is below.
  unknown = lib.subtractLists ([ "guideHold" ] ++ builtins.attrNames actions) (builtins.attrNames keysyms);
  shortcuts = assert lib.assertMsg (unknown == [ ]) "Hyprland has no action for ${toString unknown}";
    lib.concatLists (lib.mapAttrsToList (name: keys: map (keys: line (chord keys) actions.${name}) keys)
      (removeAttrs keysyms [ "guideHold" ]));

  # A crash must not leave the desktop without its bars. The compositor runs this shell, so once
  # the parent is gone there is nothing left to restart for. With 78 the shell says that it can
  # never start, and has told the user why. Its session menu is missing then, so log out directly.
  leave = lib.findFirst (_: true) [ "Super" "Shift" "E" ] (keysyms.session or [ ]);
  # Without a GPU, GTK would still emulate one, which takes far more memory than its own renderer.
  renderer = "if [ \"$(hyprctl atowm renderer)\" = software ]; then "
    + "export GSK_RENDERER=\"\${GSK_RENDERER:-cairo}\"; fi; ";
  start = "${prepare}${renderer}until ${shell}; do "
    + "if [ $? = 78 ]; then "
    + "hyprctl eval ${lib.escapeShellArg (line (chord leave) (once "hl.dsp.exit()"))}; "
    + "exec hyprctl notify 1 600000 0 ${lib.escapeShellArg "Press ${lib.concatStringsSep "+" leave} to log out"}; fi; "
    + "kill -0 $PPID || exit; sleep 1; done";

  # Holding Super shows the workspace numbers. Letting go always reaches the shell, even after
  # another shortcut, because it also ends browsing.
  super = [
    (line "SUPER + SUPER_L" { dispatch = event "super-release";
      options = { release = true; transparent = true; non_consuming = true; ignore_mods = true; }; })
  ] ++ lib.optional (keysyms.guideHold or [ ] != [ ]) (line "SUPER_L" {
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
  -- Dialogs dim the desktop themselves, and most surfaces never move.
  hl.layer_rule({ match = { namespace = "^(wallpaper|backdrop|bar|sidebar-guide|prompt|previews|guide)$" }, no_anim = true })
  -- The sidebar moves along with the windows that make room for it.
  hl.layer_rule({ match = { namespace = "^sidebar(-edge)?$" }, animation = "slide left" })
  -- The bar gets its edge of the screen first and lies below the sidebar.
  hl.layer_rule({ match = { namespace = "^bar$" }, order = 1 })
  -- Some applications restore a maximized window, which would cover the tiles beside it.
  hl.window_rule({ match = { class = ".*" }, suppress_event = "maximize" })
  hl.monitor({ output = "", mode = "preferred", position = "auto", scale = "auto" })
  hl.bind("SUPER + mouse:272", hl.dsp.window.drag(), { mouse = true })
  hl.bind("SUPER + mouse:273", hl.dsp.window.resize(), { mouse = true })
  ${lib.concatStringsSep "\n" (shortcuts ++ super)}
  hl.on("hyprland.start", function() hl.exec_cmd(${toLua start}) end)
  ${extraConfig}
''
