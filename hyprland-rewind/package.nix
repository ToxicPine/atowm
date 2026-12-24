# The recorder, codec and file format are sway-rewind's. Only compositor.py differs.
{ callPackage }:
callPackage ../sway-rewind/package.nix {
  name = "hyprland-rewind";
  compositor = ./compositor.py;
  compositorName = "Hyprland";
}
