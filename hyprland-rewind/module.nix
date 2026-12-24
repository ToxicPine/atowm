import ../sway-rewind/service.nix {
  name = "hyprland-rewind";
  compositorName = "Hyprland";
  package = ./package.nix;
  # Hyprland has no target of its own that every setup starts. Other desktops start this one too.
  target = "graphical-session.target";
  condition = "HYPRLAND_INSTANCE_SIGNATURE";
}
