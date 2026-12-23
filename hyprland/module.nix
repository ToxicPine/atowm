{ packageFor }:
{ config, lib, options, pkgs, ... }:
let
  atowm = config.programs.atowm;
  cfg = atowm.hyprland;
  hyprland = config.programs.hyprland.package;
  # Hyprland only loads plugins that were built for exactly its own version.
  plugin = pkgs.callPackage ./plugin/package.nix { inherit hyprland; };
  bindings = import ../atowm/keybindings.nix {
    inherit lib;
    overrides = atowm.keybindings;
    clipboard = atowm.clipboard.enable;
    takeAction = atowm.takeAction.enable;
    tray = atowm.topBar.tray.enable;
    waterfall = atowm.waterfall.enable;
    session = true;
  };
  settings = pkgs.writeText "atowm-hyprland.json" (builtins.toJSON {
    appearance = { inherit (cfg) theme colorScheme; };
    inherit (atowm) autocomplete clipboard defaultWorkspacePreset notifications sidebar statusItems
      takeAction topBar workspacePresets;
    keybindings = bindings.labels;
    wallpaper = {
      default = background atowm.wallpaper;
      outputs = lib.mapAttrs (_: background) atowm.wallpaper.outputs;
    };
  });
  # The themes have a desktop of their own. It replaces the mesh, which only suits one of them.
  background = { image, mode, color, ... }:
    let mesh = image == options.programs.atowm.wallpaper.image.default;
    in if mesh && mode == null && color == null then null else {
      inherit color;
      image = if image == null then null else "${image}";
      mode = if mode != null then mode else if mesh then "tile" else "fill";
    };
  target = "atowm-hyprland.target";
  lua = pkgs.writeText "atowm-hyprland.lua" (import ./session.nix {
    inherit lib;
    inherit (bindings) labels;
    inherit (cfg) extraConfig;
    plugin = "${plugin}/${plugin.library}";
    # Services need the display before they start.
    prepare = "systemctl --user import-environment WAYLAND_DISPLAY XDG_CURRENT_DESKTOP HYPRLAND_INSTANCE_SIGNATURE; "
      + "systemctl --user start ${target}; ";
    shell = "${lib.getExe cfg.package} --config ${settings}";
  });
  start = pkgs.writeShellApplication {
    name = "atowm-hyprland-session";
    runtimeInputs = [ hyprland pkgs.systemd ];
    text = ''
      # A session that crashed can leave its target active, and its services with it.
      stop() { systemctl --user stop ${target}; }
      stop
      trap stop EXIT
      export XCURSOR_THEME="''${XCURSOR_THEME:-Adwaita}" XCURSOR_SIZE="''${XCURSOR_SIZE:-24}"
      start-hyprland -- --config ${lua} "$@"
    '';
  };
  session = pkgs.writeTextFile {
    name = "atowm-hyprland-session";
    destination = "/share/wayland-sessions/atowm-hyprland.desktop";
    text = ''
      [Desktop Entry]
      Name=atowm (Hyprland)
      Comment=Task-oriented Hyprland desktop
      Exec=${lib.getExe start}
      Type=Application
      DesktopNames=Hyprland
    '';
    passthru = { inherit settings lua; providedSessions = [ "atowm-hyprland" ]; };
  };
in {
  options.programs.atowm.hyprland = {
    enable = lib.mkEnableOption ''
      a second login session that runs atowm on Hyprland. It shares workspaces, shortcuts and
      settings with the Sway session
    '';
    package = lib.mkOption {
      type = lib.types.package;
      default = packageFor pkgs;
      defaultText = lib.literalMD "atowm’s Hyprland shell";
      description = "Hyprland shell package used by the session.";
    };
    theme = lib.mkOption {
      type = lib.types.strMatching "[^./][^/]*";
      default = "adwaita";
      example = "prophecy";
      description = ''
        Theme folder name. `adwaita` uses libadwaita’s own styles and icons. `prophecy` is the Sway
        session’s look. Others come from `atowm/themes` in the XDG data directories.
      '';
    };
    colorScheme = lib.mkOption {
      type = lib.types.enum [ "system" "light" "dark" ];
      default = "system";
      description = "Colour scheme for themes that have both. System follows the desktop portal.";
    };
    extraConfig = lib.mkOption {
      type = lib.types.lines;
      default = "";
      example = lib.literalExpression ''"hl.monitor({ output = 'eDP-1', mode = 'preferred', position = 'auto', scale = 1.5 })"'';
      description = "Hyprland settings in Lua, added after atowm’s own. Use it for input devices and monitors.";
    };
  };
  config = lib.mkIf cfg.enable {
    assertions = [{
      assertion = atowm.enable;
      message = "programs.atowm.hyprland.enable adds a session to atowm. Set programs.atowm.enable too.";
    }];
    programs.hyprland.enable = true;
    systemd.user.targets.${lib.removeSuffix ".target" target} = {
      description = "atowm session on Hyprland";
      bindsTo = [ "graphical-session.target" ];
      wants = [ "graphical-session-pre.target" ];
      after = [ "graphical-session-pre.target" ];
    };
    systemd.user.services.atowm-hyprland-polkit-agent = lib.mkIf atowm.polkitAgent.enable {
      description = "Graphical polkit authentication agent for Hyprland";
      wantedBy = [ target ];
      partOf = [ target ];
      serviceConfig = {
        ExecStart = "${pkgs.polkit_gnome}/libexec/polkit-gnome-authentication-agent-1";
        Restart = "on-failure";
        RestartSec = 1;
        Slice = "session.slice";
      };
    };
    services.displayManager.sessionPackages = [ session ];
    environment.systemPackages = [ cfg.package start pkgs.adwaita-icon-theme ];
  };
}
