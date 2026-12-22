{ pkgs, nixosSystem, modules, packages }:
let
  evaluate = module: settings: (nixosSystem {
    system = pkgs.stdenv.hostPlatform.system;
    modules = [
      module
      {
        system.stateVersion = "26.05";
        programs.atowm = settings;
        users.users.example.isNormalUser = true;
        users.users.custom = {
          isNormalUser = true;
          shell = pkgs.bashInteractive;
        };
      }
    ];
  }).config;
  validLayout = local: let
    presets = (pkgs.lib.evalModules {
      modules = [{
        options.layouts = import ./atowm/workspace-presets.nix { inherit (pkgs) lib; };
        config.layouts.Test = { inherit local; };
      }];
    }).config.layouts;
  in (builtins.tryEval (builtins.deepSeq presets true)).success;
  terminal = { localCommand = [ "kitty" ]; };
  wm = evaluate modules.wm { enable = true; };
  agent = wm.systemd.user.services.atowm-polkit-agent;
  agents = [ packages.codex packages.opencode packages.claude-code packages.antigravity ];
  agentDesktop = evaluate modules.wm {
    enable = true;
    codex.enable = true;
    opencode.enable = true;
    claude-code.enable = true;
    antigravity.enable = true;
  };
  kitty = evaluate modules.kitty { kitty.enable = true; };
  shell = evaluate modules.nushell { nushell.enable = true; };
  themed = evaluate modules.nushell {
    nushell = { enable = true; setDefaultShell = false; };
  };
  custom = evaluate modules.default {
    enable = true;
    package = packages.default;
    kitty.enable = false;
    polkitAgent.enable = false;
    keybindings = { launcher = [ "Super+Y" "Alt+F2" ]; history = null; };
    defaultWorkspacePreset = { local = "Dev"; remote = "Monitor"; };
    workspacePresets.Monitor.remote = [ { remoteCommand = [ "htop" ]; } ];
    workspacePresets.Dev = {
      local = [ { localCommand = [ "kitty" ]; } ];
      remote = [
        { localApp = "editor.desktop"; }
        { remoteApp = "browser.desktop"; rightOf = 1; size = 40; }
        { remoteCommand = [ "htop" ]; below = 2; }
      ];
    };
    sidebar = { maxDockedRows = 5; showToggleButton = false; showShortcutHints = false; };
    takeAction = { enable = true; codexHome = "/work/codex"; profile = "work"; };
    autocomplete = {
      codexHome = "/preview/codex";
      model = "preview-model";
      reasoningEffort = "medium";
      debounceMs = 300;
      minConfidence = 0.9;
      timeoutSeconds = 12;
    };
    clipboard = { enable = true; images = false; limit = 12; minutes = 5; maxBytes = 2048; };
    topBar.clock.enable = false;
    topBar.battery.enable = false;
    topBar.keyboard.enable = false;
    topBar.tray.enable = false;
    wallpaper = {
      image = ./atowm/src/atowm/theme/art/meridian.png;
      mode = "fill";
      color = "#162030";
      outputs."eDP-1".mode = "fit";
      outputs."DP-1".image = "/home/example/Pictures/Night sky.png";
      outputs."DP-2".image = null;
    };
  };
  kittyConfig = "xdg/kitty/kitty.conf";
  both = evaluate modules.default { enable = true; nushell.enable = true; };
  cameras = evaluate {
    imports = [ modules.wm ];
    services.pipewire.enable = true;
  } { enable = true; };
  systemAudio = evaluate {
    imports = [ modules.wm ];
    services.pipewire = { enable = true; systemWide = true; };
  } { enable = true; };
  laptop = evaluate ({ config, lib, ... }: {
    imports = [ modules.wm ];
    services.tlp.enable = lib.mkDefault (!config.services.power-profiles-daemon.enable);
  }) { enable = true; };
  tlp = evaluate {
    imports = [ modules.workstation ];
    services.tlp.enable = true;
  } { workstation = { enable = true; user = "example"; }; };
  cameraService = cameras.systemd.user.services.atowm-camera;
  sharing = evaluate modules.wm { enable = true; waterfall.enable = true; };
  waterfallStyle = "xdg/waterfall/style.css";
  inactive = evaluate modules.workstation { };
  workstation = evaluate {
    imports = [ modules.workstation ];
    networking.hostName = "laptop";
    fileSystems."/" = { device = "/dev/test"; fsType = "btrfs"; };
    services.upower.enable = false;
    services.power-profiles-daemon.enable = false;
    services.tailscale.interfaceName = "tailnet0";
    services.xs.port = 3022;
    services.tailscale.extraSetFlags = [ "--accept-dns=false" ];
  } {
    workstation = { enable = true; user = "example"; };
    waterfall.enable = false;
  };
  firewall = workstation.networking.firewall;
  localOnly = evaluate {
    imports = [ modules.workstation ];
    networking.firewall.enable = false;
  } { workstation = { enable = true; user = "example"; }; };
  settingsOf = host: (pkgs.lib.findFirst (p: p ? settings) null host.services.displayManager.sessionPackages).settings;
  inherit (packages) kitty-theme nushell-theme waterfall;
in
assert import ./atowm/tests/keybindings.nix { inherit (pkgs) lib; };
assert wm.programs.atowm.keybindings == {};
assert custom.programs.atowm.keybindings == { launcher = [ "Super+Y" "Alt+F2" ]; history = null; };
assert !(builtins.tryEval (builtins.length (evaluate modules.wm {
  enable = true;
  keybindings.launcher = "Super+C";
}).assertions)).success;
assert builtins.all (client: !(builtins.elem client wm.environment.systemPackages)) agents;
assert builtins.all (client: builtins.elem client agentDesktop.environment.systemPackages) agents;
assert wm.security.polkit.enable;
assert agent.wantedBy == [ "sway-session.target" ] && agent.partOf == agent.wantedBy;
assert !(custom.systemd.user.services ? atowm-polkit-agent);
assert !(inactive.systemd.user.services ? atowm-polkit-agent);
assert cameras.services.pipewire.wireplumber.extraConfig."90-atowm-camera"."wireplumber.profiles".main."hardware.video-capture" == "disabled";
assert cameraService.wantedBy == [ "pipewire.service" ];
assert cameraService.unitConfig.ConditionPathExists == "!%S/atowm/camera-disabled";
assert cameraService.environment.XDG_DATA_DIRS == cameras.systemd.user.services.wireplumber.environment.XDG_DATA_DIRS;
assert !(systemAudio.systemd.user.services ? atowm-camera);
assert !(systemAudio.services.pipewire.wireplumber.extraConfig ? "90-atowm-camera");
assert !(builtins.elem waterfall wm.environment.systemPackages);
assert !builtins.hasAttr waterfallStyle wm.environment.etc;
assert !wm.programs.atowm.clipboard.enable;
assert !wm.programs.atowm.package.withTakeAction;
assert !agentDesktop.programs.atowm.package.withTakeAction;
assert workstation.programs.atowm.takeAction.enable;
assert custom.programs.atowm.package.withTakeAction;
assert !(builtins.elem packages.codex.codex wm.programs.atowm.package.runtimeTools);
assert !(builtins.elem packages.codex.codex custom.programs.atowm.package.runtimeTools);
assert custom.programs.atowm.clipboard == {
  enable = true; images = false; limit = 12; minutes = 5; maxBytes = 2048;
};
assert wm.programs.atowm.statusItems == [ ] && wm.programs.atowm.extraSwayConfig == "";
assert validLayout [ terminal (terminal // { tabWith = 1; }) ];
assert !(validLayout [ { remoteCommand = [ "htop" ]; } ]);
assert !(validLayout [ (terminal // { localApp = "kitty.desktop"; }) ]);
assert !(validLayout [ terminal (terminal // { below = 2; }) ]);
assert !(validLayout [ terminal (terminal // { tabWith = 1; size = 50; }) ]);
assert wm.programs.atowm.workspacePresets == {};
assert wm.programs.atowm.defaultWorkspacePreset == { local = null; remote = null; };
assert custom.programs.atowm.defaultWorkspacePreset == { local = "Dev"; remote = "Monitor"; };
assert custom.programs.atowm.workspacePresets.Dev.local == [ { localCommand = [ "kitty" ]; } ];
assert builtins.elem { remoteApp = "browser.desktop"; rightOf = 1; size = 40; }
  custom.programs.atowm.workspacePresets.Dev.remote;
assert wm.programs.atowm.sidebar == {
  maxDockedRows = 3; showToggleButton = true; showShortcutHints = true;
};
assert custom.programs.atowm.sidebar == {
  maxDockedRows = 5; showToggleButton = false; showShortcutHints = false;
};
assert wm.programs.atowm.wallpaper == {
  image = "${wm.programs.atowm.package}/share/atowm/mesh.png";
  mode = null;
  color = null;
  outputs = { };
};
assert custom.programs.atowm.wallpaper.outputs."eDP-1" == {
  image = custom.programs.atowm.wallpaper.image;
  mode = "fit";
  color = "#162030";
};
assert custom.programs.atowm.wallpaper.outputs."DP-1".mode == "fill";
assert custom.programs.atowm.wallpaper.outputs."DP-2".image == null;
assert sharing.programs.atowm.statusItems == [ "waterfall" ];
assert builtins.elem waterfall sharing.environment.systemPackages;
assert builtins.hasAttr waterfallStyle sharing.environment.etc;
assert builtins.elem pkgs.adwaita-icon-theme sharing.environment.systemPackages;
assert wm.programs.sway.enable && wm.users.defaultUserShell == pkgs.bashInteractive;
assert wm.programs.atowm.topBar == {
  keyboard.enable = true;
  clock = { enable = true; showDate = false; };
  battery = { enable = true; showPercentage = false; };
  tray = { enable = true; maxIcons = null; };
};
assert !custom.programs.atowm.topBar.clock.enable;
assert !custom.programs.atowm.topBar.keyboard.enable;
assert !custom.programs.atowm.topBar.tray.enable;
assert wm.services.upower.enable && !custom.services.upower.enable;
assert wm.services.power-profiles-daemon.enable && !tlp.services.power-profiles-daemon.enable;
assert tlp.services.upower.enable;
assert localOnly.services.upower.enable && localOnly.services.power-profiles-daemon.enable;
assert laptop.services.power-profiles-daemon.enable && !laptop.services.tlp.enable;
assert builtins.elem pkgs.kitty wm.environment.systemPackages;
assert !(builtins.elem pkgs.foot wm.programs.sway.extraPackages);
assert !shell.programs.sway.enable && shell.users.users.example.shell == pkgs.nushell;
assert !(shell.programs.atowm ? kitty);
assert !builtins.hasAttr kittyConfig shell.environment.etc;
assert !kitty.programs.sway.enable && kitty.users.defaultUserShell == pkgs.bashInteractive;
assert !(kitty.programs.atowm ? nushell);
assert kitty.environment.etc.${kittyConfig}.source == "${kitty-theme}/share/atowm/kitty.conf";
assert wm.environment.etc.${kittyConfig}.source == kitty.environment.etc.${kittyConfig}.source;
assert !(builtins.elem nushell-theme wm.environment.systemPackages);
assert !builtins.hasAttr kittyConfig custom.environment.etc;
assert builtins.elem pkgs.kitty custom.environment.systemPackages;
assert builtins.elem nushell-theme themed.environment.systemPackages;
assert themed.users.defaultUserShell == pkgs.bashInteractive;
assert !builtins.hasAttr kittyConfig themed.environment.etc;
assert both.programs.sway.enable && both.users.defaultUserShell == pkgs.nushell;
assert both.users.users.root.shell == pkgs.bashInteractive;
assert both.users.users.custom.shell == pkgs.bashInteractive;
assert builtins.elem pkgs.nushell both.environment.shells;
assert builtins.elem nushell-theme both.environment.systemPackages;
assert builtins.hasAttr kittyConfig both.environment.etc;
assert builtins.elem "/share/nushell" both.environment.pathsToLink;
assert !inactive.programs.atowm.enable && !inactive.determinate.enable;
assert !(builtins.elem "https://cache.numtide.com" inactive.nix.settings.substituters);
assert inactive.programs.skills.users == { };
assert workstation.programs.atowm.enable && !workstation.programs.atowm.waterfall.enable;
assert workstation.services.xs.user == "example" && workstation.services.t3code.user == "example";
assert builtins.attrNames workstation.programs.skills.users == [ "example" ];
assert !(workstation.users.users ? user) && workstation.users.users.example.hashedPassword == null;
assert !(builtins.elem "wheel" workstation.users.users.example.extraGroups);
assert !(workstation.programs.direnv.settings ? whitelist);
assert workstation.networking.hostName == "laptop" && workstation.fileSystems."/".fsType == "btrfs";
assert !(workstation.fileSystems ? "/boot") && !workstation.boot.loader.systemd-boot.enable;
assert !(workstation.systemd.services ? upower) && !(workstation.systemd.services ? power-profiles-daemon);
assert workstation.services.tailscale.extraSetFlags == [ "--accept-dns=false" ];
assert workstation.services.xs.host == "0.0.0.0" && workstation.services.t3code.host == "0.0.0.0";
assert builtins.all (port:
  builtins.elem port firewall.interfaces.tailnet0.allowedTCPPorts
  && !(builtins.elem port firewall.allowedTCPPorts)
) [ 3022 3773 ];
assert localOnly.services.xs.host == "127.0.0.1" && localOnly.services.t3code.host == "127.0.0.1";
pkgs.runCommand "atowm-module-check" {
  nativeBuildInputs = with pkgs; [
    gobject-introspection xvfb-run (python3.withPackages (p: [ p.pygobject3 ]))
  ];
  buildInputs = [ pkgs.gtk4 pkgs.libadwaita pkgs.gsettings-desktop-schemas pkgs.gtk3 pkgs.gtk-layer-shell ];
} ''
  test -x ${agent.serviceConfig.ExecStart}
  test ! -e ${wm.programs.atowm.package}/bin/atowm-action-codex
  test -x ${custom.programs.atowm.package}/bin/atowm-action-codex
  export HOME="$TMPDIR" GTK_A11Y=none GSK_RENDERER=cairo GSETTINGS_BACKEND=memory
  export XDG_DATA_DIRS="$GSETTINGS_SCHEMAS_PATH:$XDG_DATA_DIRS"
  xvfb-run -a python3 ${./gtk4-theme/check.py} ${packages.palette} \
    ${packages.gtk4-theme}/share/atowm/gtk4.css ${./skydive/src/desktop/style.css} \
    ${sharing.environment.etc.${waterfallStyle}.source}
  # The session refuses settings it does not know, so it must accept every option here.
  for settings in ${settingsOf wm} ${settingsOf custom} ${settingsOf sharing}; do
    ${packages.default.env}/bin/python -c '
import sys
from pathlib import Path
from atowm.autocomplete import Autocomplete
from atowm.workspaces.action_server import ActionOptions
from atowm.settings import Settings
settings = Settings.load(Path(sys.argv[1]), nested=False)
custom = sys.argv[1] == sys.argv[2]
assert settings.autocomplete == (Autocomplete("preview-model", "medium", 300, 0.9, 12, "/preview/codex") if custom else Autocomplete())
assert bool(settings.keys.first("takeAction")) == custom
assert settings.take_action == (ActionOptions(enable=True, codexHome="/work/codex", profile="work") if custom else ActionOptions())' "$settings" "${settingsOf custom}"
  done
  touch "$out"
''
