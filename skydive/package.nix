{ lib, rustPlatform, pkg-config, nasm, gettext, wrapGAppsHook4
, gtk4, gtk4-layer-shell, libadwaita, libopus, pipewire, libxkbcommon, wayland
, libx11, libxcb, libxcursor, libxi, libxrandr
, dbus, glib, jq, python3, stdenv, xvfb-run
, grim, wtype, pulseaudio, makeFontsConf, adwaita-fonts, adwaita-icon-theme, writeText }:
let
  src = lib.fileset.toSource {
    root = ./.;
    fileset = lib.fileset.unions [
      ./Cargo.toml ./Cargo.lock ./build.rs ./LICENSE ./src ./vendor
      ./examples ./packaging ./po ./schemas ./tests
    ];
  };
  manifest = (builtins.fromTOML (builtins.readFile ./Cargo.toml)).package;
  libraries = [ libxkbcommon wayland libx11 libxcb libxcursor libxi libxrandr ];
in rustPlatform.buildRustPackage {
  pname = "waterfall";
  inherit src;
  inherit (manifest) version;
  cargoLock.lockFile = ./Cargo.lock;
  nativeBuildInputs = [ pkg-config nasm gettext wrapGAppsHook4 rustPlatform.bindgenHook ];
  buildInputs = [ gtk4 gtk4-layer-shell libadwaita libopus pipewire ] ++ libraries;
  FONTCONFIG_FILE = makeFontsConf {
    fontDirectories = [ adwaita-fonts ];
    includes = [ (writeText "waterfall-fonts.conf" ''
      <fontconfig>
        <alias><family>sans-serif</family><prefer><family>Adwaita Sans</family></prefer></alias>
        <alias><family>monospace</family><prefer><family>Adwaita Mono</family></prefer></alias>
      </fontconfig>
    '') ];
  };
  nativeCheckInputs = [ dbus glib.bin jq python3 xvfb-run ];
  preCheck = ''
    export LD_LIBRARY_PATH="${lib.makeLibraryPath [ wayland ]}"
  '';
  postCheck = ''
    # Ask Cargo for the test-only offline provider built by the check phase.
    fixture=$(cargo test --offline --lib --no-run --message-format=json \
      --target "${stdenv.hostPlatform.rust.rustcTarget}" --profile "$cargoCheckType" \
      | jq -er 'select(.target.name == "waterfall" and .executable != null) | .executable')
    export XDG_RUNTIME_DIR=$(mktemp -d)
    export XDG_DATA_DIRS="$GSETTINGS_SCHEMAS_PATH:$XDG_DATA_DIRS"
    export GSETTINGS_BACKEND=memory GSK_RENDERER=cairo GTK_A11Y=none
    xvfb-run -a dbus-run-session --config-file=${dbus}/share/dbus-1/session.conf -- \
      python3 tests/cli.py --private-bus "$(dirname "$fixture")/../waterfall" "$fixture"
  '';
  postInstall = ''
    cp -r packaging/share "$out/"
    install -Dm644 LICENSE "$out/share/licenses/waterfall/LICENSE"
    makeWrapper "$out/bin/waterfall" "$out/bin/waterfall-preferences" --add-flags preferences
  '';
  preFixup = ''
    gappsWrapperArgs+=(
      --suffix XDG_DATA_DIRS : "${adwaita-icon-theme}/share"
      --prefix PATH : "${lib.makeBinPath [ grim wtype pulseaudio ]}"
      --suffix LD_LIBRARY_PATH : "${lib.makeLibraryPath libraries}"
    )
  '';
  meta = {
    description = manifest.description;
    homepage = manifest.repository;
    license = lib.licenses.mit;
    mainProgram = "waterfall";
    platforms = lib.platforms.linux;
  };
}
