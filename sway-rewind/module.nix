import ./service.nix {
  name = "sway-rewind";
  compositorName = "Sway";
  package = ./package.nix;
  target = "sway-session.target";
}
