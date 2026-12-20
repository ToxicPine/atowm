# NixOS workstations

The main flake exports `nixosConfigurations.x86_64-linux` and `nixosConfigurations.aarch64-linux`. Both use the [same desktop and services](../nixos/default.nix). To build without installing, run the command for your Linux builder from the repository root.

```sh
nix build .#nixosConfigurations.x86_64-linux.config.system.build.toplevel
nix build .#nixosConfigurations.aarch64-linux.config.system.build.toplevel
```

Each build [checks the installed profile](../nixos/check.nix), including the browser launcher, printing tools, skill links and Nushell hooks.

## Install on a UEFI machine

The [boot configuration](../nixos/boot.nix) expects an ext4 root labelled `nixos` and a FAT EFI system partition labelled `ESP` mounted at `/boot`. It includes common storage and virtio drivers. Adapt it before installation for different filesystems, encryption, early GPU drivers or boards that require their own firmware and bootloader.

From the NixOS installer, mount those filesystems at `/mnt` and `/mnt/boot`. Run the following from the checkout, replacing `x86_64-linux` with `aarch64-linux` for Arm64. The cache options let the installer use [Determinate's binary cache](https://docs.determinate.systems/guides/nixos-installation/) and Numtide's agent packages before the system configuration takes effect.

```sh
sudo nixos-install --flake .#x86_64-linux \
  --option extra-substituters 'https://install.determinate.systems https://cache.numtide.com' \
  --option extra-trusted-public-keys 'cache.flakehub.com-3:hJuILl5sVK4iKm86JzgdXW12Y2Hwd5G07qKtHTOcDCM= niks3.numtide.com-1:DTx8wZduET09hRmMtKdQDxNNthLQETkc/yaX7M4qK0g='
sudo nixos-enter --root /mnt -c 'passwd atowm'
```

The second command sets the password for the `atowm` administrator account. The flake contains no login password. Hold **Space** during startup to open systemd-boot and choose a previous generation. Press **Esc** during the [Plymouth splash](login.md) to see boot messages.

## First session

- Sign in as `atowm`. Press **Super+Return** for Kitty and Nushell, or **Super+D** to launch [qutebrowser](https://qutebrowser.org/). Use **o** to open a URL and **f** to follow links by keyboard.
- Run `nmtui` for networking and `sudo tailscale up --ssh --accept-routes` to authenticate. Tailnet policy controls SSH access. The system reapplies both preferences on boot.
- For a trusted flake project, put `use flake` in its `.envrc` and run `direnv allow`. [direnv-instant](https://github.com/Mic92/direnv-instant) uses Kitty's private runtime socket for background loading. Nushell picks up the result on the next prompt or command. Outside a supported multiplexer, loading is synchronous.
- Run `codex` to sign in. T3 Code listens at `http://127.0.0.1:3773` and xs at `127.0.0.1:3021`. Check both with `systemctl --user status t3code xs`. The skills module links browser, desktop, Google Workspace and xs skills into both `~/.agents/skills` and `~/.codex/skills`.
- Use `lpadmin`, `lpstat` and `lp` for printing. CUPS listens on its Unix socket with the web interface disabled. PipeWire handles audio, `fwupdmgr` manages firmware and `flatpak` is ready for your choice of remote.
