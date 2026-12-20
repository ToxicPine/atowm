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
  wm = evaluate modules.wm { enable = true; };
  kitty = evaluate modules.kitty { kitty.enable = true; };
  shell = evaluate modules.nushell { nushell.enable = true; };
  themed = evaluate modules.nushell {
    nushell = { enable = true; setDefaultShell = false; };
  };
  custom = evaluate modules.default {
    enable = true;
    kitty.enable = false;
    topBar.clock.enable = false;
    topBar.battery.enable = false;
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
    imports = [ modules.wm ];
    services.tlp.enable = true;
  } { enable = true; };
  cameraService = cameras.systemd.user.services.atowm-camera;
  sharing = evaluate modules.wm { enable = true; waterfall.enable = true; };
  inherit (packages) kitty-theme nushell-theme waterfall;
in
assert cameras.services.pipewire.wireplumber.extraConfig."90-atowm-camera"."wireplumber.profiles".main."hardware.video-capture" == "disabled";
assert cameraService.wantedBy == [ "pipewire.service" ];
assert cameraService.unitConfig.ConditionPathExists == "!%S/atowm/camera-disabled";
assert cameraService.environment.XDG_DATA_DIRS == cameras.systemd.user.services.wireplumber.environment.XDG_DATA_DIRS;
assert !(systemAudio.systemd.user.services ? atowm-camera);
assert !(systemAudio.services.pipewire.wireplumber.extraConfig ? "90-atowm-camera");
assert !(builtins.elem waterfall wm.environment.systemPackages);
assert wm.programs.atowm.statusItems == [ ] && wm.programs.atowm.extraSwayConfig == "";
assert sharing.programs.atowm.statusItems == [ "waterfall" ];
assert builtins.elem waterfall sharing.environment.systemPackages;
assert wm.programs.sway.enable && wm.users.defaultUserShell == pkgs.bashInteractive;
assert wm.programs.atowm.topBar == {
  clock = { enable = true; showDate = false; };
  battery = { enable = true; showPercentage = false; };
};
assert !custom.programs.atowm.topBar.clock.enable;
assert wm.services.upower.enable && !custom.services.upower.enable;
assert wm.services.power-profiles-daemon.enable && !tlp.services.power-profiles-daemon.enable;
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
pkgs.runCommand "atowm-module-check" { } "touch $out"
