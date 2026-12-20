# NixOS workstation

Add the module to your [system flake](../README.md#add-the-session-to-an-existing-system). Choose an existing account for skills, xs and T3 Code.

```nix
modules = [
  ./configuration.nix
  atowm.nixosModules.workstation
  { programs.atowm.workstation = { enable = true; user = "alice"; }; }
];
```

Your host defines hardware, bootloader, hostname, users, sudo and direnv trust.

## Reference systems

**Trusted machines only.** The account `user` has passwordless login and sudo. Direnv runs every `.envrc` under `/home/user/`, including newly cloned repositories.

For UEFI, mount the ext4 root labelled `nixos` at `/mnt` and the FAT partition labelled `ESP` at `/mnt/boot`. See [boot settings](../nixos/boot.nix) and [first-build cache options](https://docs.determinate.systems/guides/nixos-installation/).

```sh
sudo nixos-install --no-root-passwd --flake .#x86_64-linux  # or .#aarch64-linux
```

Enter `user` at the greeter. Use `nmtui` to connect and `sudo tailscale up --ssh --accept-routes` to sign in.
