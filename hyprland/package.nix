{ lib, rustPlatform, callPackage, pkg-config, gettext, wrapGAppsHook4
, gtk4, gtk4-layer-shell, libadwaita, libpulseaudio, adwaita-icon-theme
, ddcutil, gitMinimal, kitty, pipewire, pythonSet }:
let
  # Drawn from the shared palette, so the Prophecy theme cannot drift from the Sway desktop.
  palette = callPackage ../common/palette.nix { };
  notice = callPackage ../art/notice.nix { };
  mesh = ../atowm/src/atowm/theme/art/mesh.png;
  viewer = callPackage ../viewer/package.nix { inherit pythonSet; };
  tools = callPackage ../tools/package.nix { inherit pythonSet; };
  manifest = (builtins.fromTOML (builtins.readFile ./Cargo.toml)).workspace.package;
in rustPlatform.buildRustPackage {
  pname = "atowm-hyprland";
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
    install -m644 ${palette} themes/prophecy/palette.json
    install -m644 ${mesh} themes/prophecy/mesh.png
    install -m644 ${notice}/notice.png ${notice}/notice@2x.png themes/prophecy/
  '';
  nativeBuildInputs = [ pkg-config gettext wrapGAppsHook4 ];
  buildInputs = [ gtk4 gtk4-layer-shell libadwaita libpulseaudio ];
  postInstall = ''
    mkdir -p "$out/share/atowm"
    cp -r themes "$out/share/atowm/themes"
    rm "$out/share/atowm/themes/prophecy/.gitignore"
  '';
  preFixup = ''
    gappsWrapperArgs+=(
      --suffix XDG_DATA_DIRS : "$out/share:${adwaita-icon-theme}/share"
      --suffix PATH : "${lib.makeBinPath [ ddcutil gitMinimal kitty pipewire viewer tools ]}"
    )
  '';
  meta = {
    description = "Task-oriented desktop shell for Hyprland";
    license = lib.licenses.mit;
    mainProgram = "atowm-shell";
    platforms = lib.platforms.linux;
  };
}
