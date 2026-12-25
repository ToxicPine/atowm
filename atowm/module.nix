{ packageFor, actionFor }:
{ config, lib, options, pkgs, ... }:
let
  cfg = config.programs.atowm;
  pw = config.services.pipewire;
  userCameras = pw.enable && pw.wireplumber.enable && !pw.systemWide;
  # nixos-hardware defaults TLP to the inverse of power-profiles-daemon.
  # Only consult TLP's value when the user has overridden that default.
  explicitTlp = options.services.tlp.enable.highestPrio < (lib.mkDefault true).priority
    && config.services.tlp.enable;
  bindings = import ./nix/keybindings.nix {
    inherit lib;
    overrides = cfg.keybindings;
    clipboard = cfg.clipboard.enable;
    takeAction = cfg.takeAction.enable;
    tray = cfg.topBar.tray.enable;
    waterfall = cfg.waterfall.enable;
    session = true;
  };
  # Hyprland only loads plugins that were built for exactly its own version.
  hyprland = config.programs.hyprland.package;
  plugin = pkgs.callPackage ./plugin/package.nix { inherit hyprland; };
  settings = pkgs.writeText "atowm.json" (builtins.toJSON {
    inherit (cfg) defaultWorkspacePreset sshHosts workspacePresets;
    inherit (cfg) extendWorkspaces notifications sidebar statusItems topBar;
    inherit (cfg) autocomplete takeAction clipboard history projects;
    keybindings = bindings.labels;
    appearance = { inherit (cfg) theme colorScheme; };
    wallpaper = {
      default = background cfg.wallpaper;
      outputs = lib.mapAttrs (_: background) cfg.wallpaper.outputs;
    };
  });
  defaultPreset = projects: lib.mkOption {
    type = lib.types.nullOr lib.types.nonEmptyStr;
    default = null;
    example = "Dev";
    description = "Default preset for ${projects}. Leave unset to start empty.";
  };
  codexHome = purpose: lib.mkOption {
    type = lib.types.nullOr (lib.types.strMatching "/.+");
    default = null;
    description = "Absolute Codex home for ${purpose}. Leave unset to inherit CODEX_HOME.";
  };
  wallpaperOptions = defaults: {
    image = lib.mkOption {
      type = with lib.types; nullOr (either (enum [ "theme" ]) path);
      default = defaults.image;
      defaultText = lib.literalExpression (if defaults ? outputs then "config.programs.atowm.wallpaper.image" else ''"theme"'');
      description = ''
        Wallpaper file, "theme" for the theme’s own desktop, or null for a solid background.
        An absolute string is read at login.
      '';
    };
    mode = lib.mkOption {
      type = lib.types.nullOr (lib.types.enum [ "fill" "fit" "stretch" "center" "tile" ]);
      default = defaults.mode;
      defaultText = lib.literalExpression (if defaults ? outputs then "config.programs.atowm.wallpaper.mode" else "null");
      description = "Image scaling. Null fills the display.";
    };
    color = lib.mkOption {
      type = lib.types.nullOr (lib.types.strMatching "#[0-9a-fA-F]{6}");
      default = defaults.color;
      defaultText = lib.literalExpression (if defaults ? outputs then "config.programs.atowm.wallpaper.color" else "null");
      description = "Solid background, or the colour behind the image. Null uses the theme’s colour.";
    };
  };
  # Null leaves the desktop to the theme.
  background = { image, mode, color, ... }:
    if image == "theme" && color == null then null else {
      inherit color;
      image = if image == null || image == "theme" then null else "${image}";
      mode = if mode == null then "fill" else mode;
    };
  target = "atowm-session.target";
  lua = pkgs.writeText "atowm.lua" (import ./nix/session.nix {
    inherit lib;
    inherit (bindings) keysyms;
    inherit (cfg) extraConfig;
    plugin = "${plugin}/${plugin.library}";
    # Services need the display before they start.
    prepare = "systemctl --user import-environment WAYLAND_DISPLAY XDG_CURRENT_DESKTOP HYPRLAND_INSTANCE_SIGNATURE; "
      + "systemctl --user start ${target}; ";
    shell = "${lib.getExe' cfg.package "atowm-shell"} --config ${settings}";
  });
  start = pkgs.writeShellApplication {
    name = "atowm-session";
    runtimeInputs = [ hyprland pkgs.systemd ];
    text = ''
      # A session that crashed can leave its target active, and its services with it.
      # Services that start in every session use the instance to tell which one this is.
      stop() {
        systemctl --user stop ${target}
        systemctl --user unset-environment HYPRLAND_INSTANCE_SIGNATURE
      }
      stop
      trap stop EXIT
      export XCURSOR_THEME="''${XCURSOR_THEME:-Adwaita}" XCURSOR_SIZE="''${XCURSOR_SIZE:-24}"
      start-hyprland -- --config ${lua} "$@"
    '';
  };
  session = pkgs.writeTextFile {
    name = "atowm-session";
    destination = "/share/wayland-sessions/atowm.desktop";
    text = ''
      [Desktop Entry]
      Name=atowm
      Comment=Task-oriented desktop
      Exec=${lib.getExe start}
      Type=Application
      DesktopNames=Hyprland
    '';
    passthru = { inherit settings lua; providedSessions = [ "atowm" ]; };
  };
in {
  options.programs.atowm = {
    enable = lib.mkEnableOption "the atowm Wayland session";
    statusItems = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      internal = true;
      default = [ ];
      description = "Top-bar providers contributed by enabled integrations.";
    };
    package = lib.mkOption {
      type = lib.types.package;
      default = packageFor pkgs;
      defaultText = lib.literalMD "this flake’s package";
      description = "atowm package used by the session.";
    };
    theme = lib.mkOption {
      type = lib.types.strMatching "[^./][^/]*";
      default = "adwaita";
      example = "prophecy";
      description = ''
        Theme folder name. `adwaita` uses libadwaita’s own styles and icons. `prophecy` is burgundy
        enamel, steel and glass. Others come from `themePackages`, or from `atowm/themes` in the XDG
        data directories.
      '';
    };
    themePackages = lib.mkOption {
      type = lib.types.listOf lib.types.package;
      default = [ ];
      description = "Packages with more themes, as `share/atowm/themes/<name>`. `prophecy` adds its own when it is selected.";
    };
    colorScheme = lib.mkOption {
      type = lib.types.enum [ "system" "light" "dark" ];
      default = "system";
      description = "Colour scheme for themes that have both. System follows the desktop portal.";
    };
    sshHosts = lib.mkOption {
      type = lib.types.listOf (lib.types.strMatching
        "([A-Za-z0-9._][A-Za-z0-9._-]*@)?([A-Za-z0-9._][A-Za-z0-9._-]*|\\[[0-9A-Fa-f:.]+])(:[1-9][0-9]*)?");
      apply = lib.unique;
      default = [ ];
      example = [ "dev" "sam@build.example:2222" ];
      description = ''
        SSH hosts to offer for workspaces and Take Action, in this order. Any other host
        still works when you type its address.
        Write each one as [user@]host[:port]. Host names can be aliases from the SSH
        configuration, which also sets keys, jump hosts and every other detail.
      '';
    };
    workspacePresets = import ./nix/workspace-presets.nix { inherit lib; };
    defaultWorkspacePreset.local = defaultPreset "Home and local projects";
    defaultWorkspacePreset.remote = defaultPreset "SSH projects";
    wallpaper = wallpaperOptions { image = "theme"; mode = null; color = null; } // {
      outputs = lib.mkOption {
        type = lib.types.attrsOf (lib.types.submodule { options = wallpaperOptions cfg.wallpaper; });
        default = { };
        description = "Wallpaper overrides by output name or identifier. Omitted fields inherit the session settings.";
      };
    };
    extendWorkspaces = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = "Extend each workspace over all monitors, which then switch together. By default, each monitor shows a workspace of its own.";
    };
    sidebar = {
      maxDockedRows = lib.mkOption {
        type = lib.types.ints.positive;
        default = 3;
        description = "Maximum rows before scrolling in each expanded bottom section (Working and Snoozed).";
      };
      showToggleButton = lib.mkOption {
        type = lib.types.bool;
        default = true;
        description = "Show the sidebar toggle button in both expanded and collapsed states. Super+B always works.";
      };
      showShortcutHints = lib.mkOption {
        type = lib.types.bool;
        default = true;
        description = "Show keyboard shortcut hints in the workspace guide or expanded sidebar.";
      };
    };
    polkitAgent.enable = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Start a graphical polkit authentication agent with the session. Disable this if another agent handles authentication.";
    };
    topBar = {
      keyboard.enable = lib.mkOption {
        type = lib.types.bool;
        default = true;
        description = "Show the keyboard layout switcher in the top bar when multiple layouts are available. The keyboard shortcut works independently.";
      };
      clock = {
        enable = lib.mkOption {
          type = lib.types.bool;
          default = true;
          description = "Whether to show the 24-hour clock in the top bar.";
        };
        showDate = lib.mkEnableOption "the day and abbreviated month before the time";
      };
      battery = {
        enable = lib.mkOption {
          type = lib.types.bool;
          default = true;
          description = "Show the system battery when present and enable UPower by default.";
        };
        showPercentage = lib.mkEnableOption "the charge percentage beside the battery icon";
      };
      tray = {
        enable = lib.mkOption {
          type = lib.types.bool;
          default = true;
          description = "Show the status icons of running applications in the top bar.";
        };
        maxIcons = lib.mkOption {
          type = lib.types.nullOr lib.types.ints.unsigned;
          default = null;
          example = 5;
          description = "Most icons to show before the rest move into the tray menu. Null shows as many as fit.";
        };
      };
    };
    takeAction = {
      enable = lib.mkEnableOption "Take Action and its private Codex runtime";
      codexHome = codexHome "Take Action skills and sessions";
      profile = lib.mkOption {
        type = lib.types.nullOr (lib.types.strMatching "[a-zA-Z0-9_-]+");
        default = null;
        description = "Codex CLI profile for the Take Action terminal and History.";
      };
    };
    autocomplete = {
      codexHome = codexHome "draft previews";
      model = lib.mkOption {
        type = lib.types.nonEmptyStr;
        default = "gpt-6-luna";
        description = "Codex model for inline completion and draft interpretation.";
      };
      reasoningEffort = lib.mkOption {
        type = lib.types.nonEmptyStr;
        default = "low";
        description = "Reasoning effort supported by the autocomplete model.";
      };
      debounceMs = lib.mkOption {
        type = lib.types.ints.unsigned;
        default = 420;
        description = "Milliseconds to wait after an edit before requesting a preview.";
      };
      minConfidence = lib.mkOption {
        type = lib.types.addCheck lib.types.number (n: n >= 0 && n <= 1);
        default = 0.85;
        description = "Minimum model-reported confidence for displaying an inline suggestion.";
      };
      timeoutSeconds = lib.mkOption {
        type = lib.types.ints.positive;
        default = 25;
        description = "Maximum time in seconds to wait for an autocomplete response.";
      };
    };
    clipboard = {
      enable = lib.mkEnableOption "in-memory clipboard history for this session";
      images = lib.mkEnableOption "PNG and JPEG clipboard history" // { default = true; };
      limit = lib.mkOption {
        type = lib.types.ints.positive;
        default = 50;
        description = "Maximum entries.";
      };
      maxBytes = lib.mkOption {
        type = lib.types.ints.positive;
        default = 32 * 1024 * 1024;
        description = "Maximum total clipboard payload bytes.";
      };
      minutes = lib.mkOption {
        type = lib.types.ints.positive;
        default = 60;
        description = "Retain entries for this many minutes.";
      };
    };
    history.limit = lib.mkOption {
      type = lib.types.ints.positive;
      default = 200;
      description = "Maximum launches kept in workspace history. Older ones are dropped at the next save.";
    };
    projects.limit = lib.mkOption {
      type = lib.types.ints.positive;
      default = 100;
      description = "Maximum saved projects, including SSH addresses. Older ones are dropped at the next save.";
    };
    notifications = {
      visible = lib.mkOption {
        type = lib.types.ints.positive;
        default = 2;
        description = "Maximum previews visible at once on the focused display.";
      };
      limit = lib.mkOption {
        type = lib.types.ints.positive;
        default = 100;
        description = "Number of notifications kept in session memory, including previews.";
      };
      timeout = lib.mkOption {
        type = lib.types.ints.positive;
        default = 7;
        description = "Default preview lifetime in seconds of visible time.";
      };
      sounds = lib.mkEnableOption "the sounds that apps play with their notifications" // { default = true; };
    };
    keybindings = lib.mkOption {
      type = with lib.types; attrsOf (nullOr (either nonEmptyStr (nonEmptyListOf nonEmptyStr)));
      default = {};
      example = { launcher = [ "Super+D" "Alt+F2" ]; history = null; };
      description = ''
        Global shortcuts by action. A chord or ordered list replaces the defaults.
        Null disables an action's shortcuts. The first chord appears in compact hints.
        See docs/keybindings.md for action names and guide behavior.
      '';
    };
    extraConfig = lib.mkOption {
      type = lib.types.lines;
      default = "";
      example = lib.literalExpression ''"hl.monitor({ output = 'eDP-1', mode = 'preferred', position = 'auto', scale = 1.5 })"'';
      description = "Hyprland settings in Lua, added after atowm’s own. Use it for input devices and monitors.";
    };
  };
  config = lib.mkIf cfg.enable {
    assertions = builtins.seq bindings [{
      assertion = cfg.notifications.visible <= cfg.notifications.limit;
      message = "programs.atowm.notifications.visible cannot exceed the history limit.";
    }] ++ lib.mapAttrsToList (kind: name: {
      assertion = name == null || builtins.hasAttr name cfg.workspacePresets;
      message = "programs.atowm.defaultWorkspacePreset.${kind} must name a configured workspace preset.";
    }) cfg.defaultWorkspacePreset;
    programs.atowm.kitty.enable = lib.mkDefault true;
    programs.hyprland.enable = true;
    services.upower.enable = lib.mkIf cfg.topBar.battery.enable (lib.mkDefault true);
    services.power-profiles-daemon.enable = lib.mkDefault (
      !explicitTlp && !config.services.tlp.pd.enable
      && !config.services.auto-cpufreq.enable && !config.services.tuned.enable
      && !config.hardware.system76.power-daemon.enable
    );
    systemd.user.targets.${lib.removeSuffix ".target" target} = {
      description = "atowm session";
      bindsTo = [ "graphical-session.target" ];
      wants = [ "graphical-session-pre.target" ];
      after = [ "graphical-session-pre.target" ];
    };
    systemd.user.services.atowm-polkit-agent = lib.mkIf cfg.polkitAgent.enable {
      description = "Graphical polkit authentication agent";
      wantedBy = [ target ];
      partOf = [ target ];
      serviceConfig = {
        ExecStart = "${pkgs.polkit_gnome}/libexec/polkit-gnome-authentication-agent-1";
        Restart = "on-failure";
        RestartSec = 1;
        Slice = "session.slice";
      };
    };
    # Run just the camera monitors separately. Stopping this user service
    # withdraws their PipeWire nodes without restarting audio or desktop capture.
    services.pipewire.wireplumber.extraConfig = lib.mkIf userCameras {
      "90-atowm-camera"."wireplumber.profiles".main."hardware.video-capture" = "disabled";
    };
    systemd.user.services.atowm-camera = lib.mkIf userCameras {
      description = "WirePlumber hardware cameras";
      wantedBy = [ "pipewire.service" ];
      bindsTo = [ "pipewire.service" ];
      after = [ "pipewire.service" "wireplumber.service" ];
      unitConfig.ConditionPathExists = "!%S/atowm/camera-disabled";
      environment = config.systemd.user.services.wireplumber.environment // { GIO_USE_VFS = "local"; };
      serviceConfig = {
        ExecStart = "${pw.wireplumber.package}/bin/wireplumber -p video-capture";
        Restart = "on-failure";
        RestartSec = 1;
        LockPersonality = true;
        MemoryDenyWriteExecute = true;
        SystemCallArchitectures = "native";
        SystemCallFilter = [ "@system-service" "mincore" ];
        Slice = "session.slice";
        NoNewPrivileges = true;
      };
    };
    services.displayManager.sessionPackages = [ session ];
    environment.systemPackages = [ cfg.package start pkgs.adwaita-icon-theme pkgs.kitty ]
      ++ cfg.themePackages ++ lib.optional cfg.takeAction.enable (actionFor pkgs);
    environment.pathsToLink = [ "/share/atowm/themes" ];
    fonts.packages = with pkgs; [
      dejavu_fonts jetbrains-mono
      adwaita-fonts cantarell-fonts
      noto-fonts hack-font
      inter roboto
    ];
  };
}
