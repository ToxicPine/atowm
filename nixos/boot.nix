{ lib, ... }:
{
  # Generic UEFI installation. A host module can supply its own devices.
  boot.loader = {
    systemd-boot.enable = true;
    efi.canTouchEfiVariables = lib.mkDefault true;
    timeout = lib.mkDefault 0;
  };
  fileSystems."/" = {
    device = lib.mkDefault "/dev/disk/by-label/nixos";
    fsType = lib.mkDefault "ext4";
  };
  fileSystems."/boot" = {
    device = lib.mkDefault "/dev/disk/by-label/ESP";
    fsType = lib.mkDefault "vfat";
    options = [ "umask=0077" ];
  };
  hardware.enableRedistributableFirmware = true;
  boot.initrd.availableKernelModules = [
    "nvme" "ahci" "xhci_pci" "usb_storage" "sd_mod"
    "virtio_pci" "virtio_mmio" "virtio_blk" "virtio_scsi" "virtio_gpu"
  ];
  boot.initrd.systemd.enable = true;
}
