# atowm as the whole macOS screen, now or from login.
{ lib, writeShellApplication, wawona-desktop, desktop, session }:
writeShellApplication {
  name = "atowm-desktop";
  runtimeInputs = [ wawona-desktop ];
  runtimeEnv.ATOWM_ICON = "${desktop}/share/icons/hicolor/512x512/apps/atowm-nested.png";
  runtimeEnv.ATOWM_SESSION = lib.getExe session;
  text = builtins.readFile ./desktop.sh;
  meta = {
    description = "Run atowm as the macOS desktop";
    platforms = lib.platforms.darwin;
  };
}
