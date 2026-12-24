{ packageFor }:
{ config, lib, options, pkgs, ... }:
let
  cfg = config.programs.atowm;
  pw = config.services.pipewire;
  userCameras = pw.enable && pw.wireplumber.enable && !pw.systemWide;
  # nixos-hardware defaults TLP to the inverse of power-profiles-daemon.
  # Only consult TLP's value when the user has overridden that default.
  explicitTlp = options.services.tlp.enable.highestPrio < (lib.mkDefault true).priority
    && config.services.tlp.enable;
  bindings = import ./keybindings.nix {
    inherit lib;
    overrides = cfg.keybindings;
    clipboard = cfg.clipboard.enable;
    takeAction = cfg.takeAction.enable;
    tray = cfg.topBar.tray.enable;
    waterfall = cfg.waterfall.enable;
    session = true;
  };
  settings = pkgs.writeText "atowm.json" (builtins.toJSON cfg.shared.settings);
  hostSway = config.programs.sway.package.override {
    sway-unwrapped = pkgs.callPackage ./sway { };
  };
  mesh = "${cfg.package}/share/atowm/mesh.png";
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
      type = lib.types.nullOr lib.types.path;
      default = defaults.image;
      defaultText = if defaults ? outputs then "The session wallpaper" else "The bundled mesh";
      description = "Wallpaper file, or null for a solid background. An absolute string is read at login.";
    };
    mode = lib.mkOption {
      type = lib.types.nullOr (lib.types.enum [ "fill" "fit" "stretch" "center" "tile" ]);
      default = defaults.mode;
      defaultText = lib.literalExpression (if defaults ? outputs then "config.programs.atowm.wallpaper.mode" else "null");
      description = "Image scaling. Null tiles the bundled mesh and fills the display for other images.";
    };
    color = lib.mkOption {
      type = lib.types.nullOr (lib.types.strMatching "#[0-9a-fA-F]{6}");
      default = defaults.color;
      defaultText = lib.literalExpression (if defaults ? outputs then "config.programs.atowm.wallpaper.color" else "null");
      description = "Solid background or fallback behind the image. Null uses the theme canvas.";
    };
  };
  # Sway parses the config first, then expands image paths with wordexp.
  swayString = value: builtins.replaceStrings [ "$" ] [ "$$" ] (builtins.toJSON value);
  background = output: { image, mode, color, ... }:
    let
      base = if color == null then "$atowmCanvas" else color;
      scale = if mode != null then mode else if image == mesh then "tile" else "fill";
      source = if image == null then "${base} solid_color"
        else "${swayString (lib.escapeShellArg "${image}")} ${scale} ${base}";
    in "output ${swayString output} bg ${source}";
  swayConfig = pkgs.writeText "atowm-sway.conf" ''
    include /etc/sway/config.d/nixos.conf
    include ${cfg.package}/share/atowm/base.conf
    ${bindings.sway}
    ${background "*" cfg.wallpaper}
    ${lib.concatStringsSep "\n" (lib.mapAttrsToList background cfg.wallpaper.outputs)}
    include ''${XDG_CONFIG_HOME:-$HOME/.config}/atowm/wallpaper.conf
    exec ${cfg.package}/bin/atowm session --config ${settings}
    ${cfg.extraSwayConfig}
  '';
  start = pkgs.writeShellScriptBin "atowm-session" ''
    export XDG_CURRENT_DESKTOP=sway
    exec ${hostSway}/bin/sway --config ${swayConfig} "$@"
  '';
  session = pkgs.runCommand "atowm-session" { passthru = { inherit settings; providedSessions = [ "atowm" ]; }; } ''
    mkdir -p $out/share/wayland-sessions
    cat > $out/share/wayland-sessions/atowm.desktop <<DESKTOP
    [Desktop Entry]
    Name=atowm
    Comment=Task-oriented Sway desktop
    Exec=${start}/bin/atowm-session
    Type=Application
    DesktopNames=sway
    DESKTOP
  '';
in {
  options.programs.atowm = {
    enable = lib.mkEnableOption "the atowm Wayland session";
    statusItems = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      internal = true;
      default = [ ];
      description = "Top-bar providers contributed by enabled integrations.";
    };
    shared = lib.mkOption {
      type = lib.types.raw;
      internal = true;
      readOnly = true;
      default = {
        inherit bindings;
        settings = {
          inherit (cfg) defaultWorkspacePreset workspacePresets;
          inherit (cfg) notifications sidebar statusItems topBar;
          inherit (cfg) autocomplete takeAction clipboard;
          keybindings = bindings.labels;
        };
      };
      description = "What the Sway and Hyprland sessions have in common.";
    };
    package = lib.mkOption {
      type = lib.types.package;
      default = packageFor pkgs;
      apply = package: if package ? withTakeAction && package.withTakeAction != cfg.takeAction.enable
        then package.override { withTakeAction = cfg.takeAction.enable; }
        else package;
      description = "atowm package used by the session.";
    };
    workspacePresets = import ./workspace-presets.nix { inherit lib; };
    defaultWorkspacePreset.local = defaultPreset "Home and local projects";
    defaultWorkspacePreset.remote = defaultPreset "SSH projects";
    wallpaper = wallpaperOptions { image = mesh; mode = null; color = null; } // {
      outputs = lib.mkOption {
        type = lib.types.attrsOf (lib.types.submodule { options = wallpaperOptions cfg.wallpaper; });
        default = { };
        description = "Wallpaper overrides by output name or identifier. Omitted fields inherit the session settings.";
      };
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
        description = "Maximum entries including pins.";
      };
      maxBytes = lib.mkOption {
        type = lib.types.ints.positive;
        default = 32 * 1024 * 1024;
        description = "Maximum total clipboard payload bytes including pins.";
      };
      minutes = lib.mkOption {
        type = lib.types.ints.positive;
        default = 60;
        description = "Retain unpinned entries for this many minutes.";
      };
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
    extraSwayConfig = lib.mkOption {
      type = lib.types.lines;
      default = "";
      example = lib.literalExpression "''\n  output eDP-1 scale 1.5\n  output DP-1 scale 1.25\n''";
      description = "Host Sway settings, for example input configuration and per-output scales.";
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
    programs.sway.enable = true;
    services.upower.enable = lib.mkIf cfg.topBar.battery.enable (lib.mkDefault true);
    services.power-profiles-daemon.enable = lib.mkDefault (
      !explicitTlp && !config.services.tlp.pd.enable
      && !config.services.auto-cpufreq.enable && !config.services.tuned.enable
      && !config.hardware.system76.power-daemon.enable
    );
    # Keep Sway's other utilities and respect explicit package selections.
    programs.sway.extraPackages = lib.mkDefault
      (lib.remove pkgs.foot options.programs.sway.extraPackages.default);
    systemd.user.services.atowm-polkit-agent = lib.mkIf cfg.polkitAgent.enable {
      description = "Graphical polkit authentication agent for Sway";
      wantedBy = [ "sway-session.target" ];
      partOf = [ "sway-session.target" ];
      serviceConfig = {
        # GTK can lose the display before Sway's shutdown hook stops the target.
        ExecCondition = "${pkgs.coreutils}/bin/test -S \${SWAYSOCK}";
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
    environment.systemPackages = [ cfg.package start pkgs.kitty ];
    fonts.packages = with pkgs; [
      dejavu_fonts orbitron jetbrains-mono
      adwaita-fonts cantarell-fonts
      noto-fonts hack-font
      inter roboto
    ];
  };
}
