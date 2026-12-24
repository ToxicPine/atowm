# The session's own test of a theme, run on this one.
{ atowm, theme }:
atowm.overrideAttrs {
  pname = "atowm-prophecy-check";
  dontCargoBuild = true;
  cargoCheckType = "debug";
  cargoTestFlags = [ "--package=atowm-theme" ];
  checkFlags = [ "--ignored" ];
  env.ATOWM_THEME_PATH = "${theme}/share/atowm/themes";
  installPhase = ''touch "$out"'';
  dontFixup = true;
}
