# Wawona's Wayland core and a native window to show it in. Upstream's own app
# needs Xcode. This host only needs the open-source SDK.
{ lib, rustPlatform, pkg-config, rcodesign, libxkbcommon, apple-sdk_15, writeText, src }:
let
  manifest = builtins.fromTOML (builtins.readFile "${src}/Cargo.toml");
  info = writeText "Info.plist" (lib.generators.toPlist { escape = true; } {
    CFBundleIdentifier = "io.wawona.desktop";
    CFBundleName = "Wawona Desktop";
    CFBundleExecutable = "wawona-desktop";
    CFBundlePackageType = "APPL";
    CFBundleShortVersionString = manifest.package.version;
    NSHighResolutionCapable = true;
    NSPrincipalClass = "Host";
    NSSupportsAutomaticGraphicsSwitching = true;
    LSMinimumSystemVersion = "14.0";
  });
in rustPlatform.buildRustPackage {
  pname = "wawona-desktop";
  inherit (manifest.package) version;
  inherit src;
  cargoLock.lockFile = "${src}/Cargo.lock";
  # Upstream's retired terminal has no public sources, and nothing here uses it.
  env.RUSTFLAGS = "--cfg wawona_no_terminal";
  nativeBuildInputs = [ rcodesign pkg-config ];
  buildInputs = [ libxkbcommon apple-sdk_15 ];
  cargoBuildFlags = [ "--package" "wawona" "--lib" ];
  # The suite drives a live compositor and belongs to upstream's own CI.
  doCheck = false;
  postBuild = ''
    $CC -fobjc-arc -O2 -Wall -Wextra -Wno-unused-parameter -mmacosx-version-min=14.0 \
      Darwin/DesktopHost/*.m "$(find target -name libwawona.a -path '*release*' | head -n 1)" \
      -framework AppKit -framework ApplicationServices -framework Carbon -framework IOSurface \
      -framework QuartzCore -framework Security -framework CoreFoundation -framework Metal \
      -lxkbcommon -liconv -o wawona-desktop
  '';
  installPhase = ''
    runHook preInstall
    app="$out/Applications/Wawona Desktop.app/Contents"
    mkdir -p "$app/MacOS" "$out/bin"
    cp wawona-desktop "$app/MacOS/"
    cp ${info} "$app/Info.plist"
    # Start from inside the bundle, so macOS grants permissions to the app.
    printf '#!/bin/sh\nexec "%s/MacOS/wawona-desktop" "$@"\n' "$app" > "$out/bin/wawona-desktop"
    chmod +x "$out/bin/wawona-desktop"
    runHook postInstall
  '';
  postFixup = ''
    # A complete signature, so macOS ties permissions to the app and not to the
    # bare executable.
    rcodesign sign "$out"/Applications/*.app
  '';
  meta = {
    description = "Show a nested Wayland compositor in a native macOS window";
    homepage = "https://wawona.io";
    license = lib.licenses.mit;
    mainProgram = "wawona-desktop";
    platforms = [ "aarch64-darwin" ];
  };
}
