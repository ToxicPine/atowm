# The session's own test of a theme, run on this one.
{ atowm, theme }:
atowm.overrideAttrs {
  pname = "atowm-prophecy-check";
  ATOWM_THEME_PATH = "${theme}/share/atowm/themes";
  cargoTestFlags = [ "--package" "atowm-theme" ];
  dontBuild = true;
  installPhase = ''touch "$out"'';
  dontFixup = true;
}
