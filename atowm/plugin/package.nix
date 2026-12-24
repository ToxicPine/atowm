# Hyprland rejects plugins built for another version, so this always follows the installed one.
{ lib, hyprlandPlugins, hyprland, meson, ninja }:
hyprlandPlugins.mkHyprlandPlugin {
  inherit hyprland;
  pluginName = "atowm-hyprland-plugin";
  version = "0.1.0";
  src = lib.fileset.toSource {
    root = ./.;
    fileset = lib.fileset.unions [ ./meson.build ./src ./tests ];
  };
  nativeBuildInputs = [ meson ninja ];
  mesonBuildType = "release";
  doCheck = true;
  passthru.library = "lib/libatowm-hyprland.so";
  meta = {
    description = "Splits, tabs and stacks for atowm's Hyprland session";
    license = lib.licenses.mit;
    platforms = lib.platforms.linux;
  };
}
