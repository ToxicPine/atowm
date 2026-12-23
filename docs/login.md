# Boot and login

The default module includes two independent options. Both are off by default. Disable any other display manager before enabling login.

```nix
programs.atowm = {
  enable = true;
  plymouth.enable = true;
  login.enable = true;
};
```

The splash and sign-in panel share the Meridian skyline and the desktop’s generated enamel and glass colors. Nix renders the artwork and animation frames at build time.

Rebuild and reboot to see the splash. Plymouth uses its native two-step plugin for disk unlock, keyboard indicators and update messages. Press **Esc** during boot to see the log. Early graphics depend on the host's GPU driver being available in the initrd.

## Sign in

Enter your username, press **Enter** and follow the prompts. **Esc** cancels authentication. **F2** cycles sessions before you sign in. The first session is the default. With atowm enabled you can choose atowm or plain Sway. Enabling the [Hyprland session](../hyprland/README.md) adds **atowm (Hyprland)**. Restart and power off require a second press and follow the host's power policy.

A failed sign-in shows a six-second notification in the upper right. Click it to dismiss, or press **Enter** to retry with the selected username. Login notifications stay in the greeter and never enter desktop history.

The greeter runs as the unprivileged greetd user in Cage. Its keyboard layout follows `services.xserver.xkb`. On a successful login, greetd starts the selected Wayland session as the authenticated user. Logging out brings the greeter back.

NixOS controls authentication through `security.pam.services.greetd`. The greeter displays PAM instructions, errors, visible questions and masked prompts in sequence. Passwords, one-time codes, fingerprint readers, smart cards and security keys depend on the host's PAM modules, hardware and enrollment. The login module leaves that policy alone. Disk unlock uses the initrd's separate configuration.

## Customize

Set `programs.atowm.login.motion = false;` to skip the sign-in and desktop entrance animations. Plymouth keeps its own boot animation. With both modules enabled, Plymouth requests that the display retain its last frame as the greeter starts. A driver or video mode change can briefly blank the screen.

To use either component independently, import `atowm.nixosModules.plymouth` or `atowm.nixosModules.login` and enable the corresponding option. Without atowm or Sway, supply a session list. An explicit list replaces the defaults.

```nix
{ pkgs, ... }:
{
  programs.atowm.login = {
    enable = true;
    sessions = [
      { name = "Weston"; command = [ "${pkgs.weston}/bin/weston" ]; }
    ];
  };
}
```

Each command is an argument list. Use absolute executable paths and keep secrets out of the Nix store. Configure the selected compositor's system dependencies on the host.

## Check the installation

From another TTY, run `journalctl -b -u greetd` for the session manager and `journalctl -b -t atowm-greeter` for Cage and the sign-in panel. Keep a working TTY or previous boot generation available when changing PAM.

The greeter and Plymouth share the [Meridian renderer](../art/boot-login.nix). Plymouth renders its animation layers at build time. The greeter uses the same base image at login. The flake's `login` check compares those images, checks the initrd theme and drives the greeter over a test greetd socket on headless Sway. It exercises multi-step prompts, cancellation, retries and session selection with motion on and off.
