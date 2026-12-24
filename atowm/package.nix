{ lib, rustPlatform, callPackage, dbus, pkg-config, gettext, wrapGAppsHook4
, gtk4, gtk4-layer-shell, libadwaita, libpulseaudio, adwaita-icon-theme
, ddcutil, gitMinimal, grim, kitty, pipewire, pythonSet }:
let
  prophecy = callPackage ./themes/prophecy/art { };
  viewer = callPackage ../viewer/package.nix { inherit pythonSet; };
  tools = callPackage ../tools/package.nix { inherit pythonSet; };
  onRemote = callPackage ./on-remote.nix { inherit viewer; };
  manifest = (builtins.fromTOML (builtins.readFile ./Cargo.toml)).workspace.package;
in rustPlatform.buildRustPackage {
  pname = "atowm";
  inherit (manifest) version;
  src = lib.fileset.toSource {
    root = ./.;
    fileset = lib.fileset.unions [
      ./Cargo.toml ./Cargo.lock ./crates ./themes
      (lib.fileset.fileFilter (file: file.hasExt "po") ./po)
    ];
  };
  cargoLock.lockFile = ./Cargo.lock;
  postPatch = ''
    install -m644 ${prophecy}/* themes/prophecy/
  '';
  nativeBuildInputs = [ pkg-config gettext wrapGAppsHook4 ];
  buildInputs = [ gtk4 gtk4-layer-shell libadwaita libpulseaudio ];
  nativeCheckInputs = [ dbus ];
  postInstall = ''
    mkdir -p "$out/share/atowm"
    cp -r themes "$out/share/atowm/themes"
    rm -r "$out"/share/atowm/themes/prophecy/{.gitignore,art}
    ln -s ${tools}/bin/atowmctl ${onRemote}/bin/on-remote "$out/bin/"
    makeWrapper ${tools.env}/bin/atowm "$out/bin/atowm" --suffix PATH : "${lib.makeBinPath [ grim ]}"
  '';
  # The commands beside the shell need nothing from GTK.
  dontWrapGApps = true;
  preFixup = ''
    wrapGApp "$out/bin/atowm-shell" \
      --suffix XDG_DATA_DIRS : "$out/share:${adwaita-icon-theme}/share" \
      --suffix PATH : "$out/bin:${lib.makeBinPath [ ddcutil gitMinimal kitty pipewire viewer ]}"
  '';
  passthru = { inherit prophecy; };
  meta = {
    description = "Task-oriented desktop shell for Hyprland, and the commands that control it";
    license = lib.licenses.mit;
    mainProgram = "atowm-shell";
    platforms = lib.platforms.linux;
  };
}
