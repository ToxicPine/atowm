# Shows macOS applications as ordinary Wayland windows.
{ lib, stdenv, pkg-config, rcodesign, wayland, wayland-scanner, wayland-protocols, apple-sdk_15, writeText, src }:
let
  info = writeText "Info.plist" (lib.generators.toPlist { escape = true; } {
    CFBundleIdentifier = "io.wawona.app-bridge";
    CFBundleName = "Wawona App Bridge";
    CFBundleExecutable = "wawona-app";
    CFBundlePackageType = "APPL";
    CFBundleShortVersionString = "1";
    LSUIElement = true;
    LSMinimumSystemVersion = "14.0";
    NSHighResolutionCapable = true;
  });
in stdenv.mkDerivation {
  pname = "wawona-app";
  version = "1";
  src = "${src}/Darwin/AppBridge";
  nativeBuildInputs = [ rcodesign pkg-config wayland-scanner ];
  buildInputs = [ wayland apple-sdk_15 ];
  buildPhase = ''
    for path in stable/xdg-shell/xdg-shell stable/viewporter/viewporter \
        unstable/xdg-decoration/xdg-decoration-unstable-v1 \
        staging/ext-data-control/ext-data-control-v1 \
        staging/xdg-activation/xdg-activation-v1; do
      xml=${wayland-protocols}/share/wayland-protocols/$path.xml
      wayland-scanner client-header "$xml" "$(basename "$path")-client-protocol.h"
      wayland-scanner private-code "$xml" "$(basename "$path").c"
    done
    $CC -fobjc-arc -O2 -Wall -Wextra -Wno-unused-parameter -mmacosx-version-min=14.0 -I. *.m *.c \
      $(pkg-config --cflags --libs wayland-client) \
      -framework AppKit -framework ApplicationServices -framework Carbon -framework CoreMedia \
      -framework CoreVideo -framework IOSurface -framework ScreenCaptureKit -o wawona-app
  '';
  installPhase = ''
    app="$out/Applications/Wawona App Bridge.app/Contents"
    mkdir -p "$app/MacOS" "$out/bin"
    cp wawona-app "$app/MacOS/"
    cp ${info} "$app/Info.plist"
    # Start from inside the bundle, so macOS grants permissions to the app.
    printf '#!/bin/sh\nexec "%s/MacOS/wawona-app" "$@"\n' "$app" > "$out/bin/wawona-app"
    chmod +x "$out/bin/wawona-app"
  '';
  postFixup = ''
    # A complete signature, so macOS ties permissions to the app and not to the
    # bare executable.
    rcodesign sign "$out"/Applications/*.app
  '';
  meta = {
    description = "Show macOS applications as Wayland windows";
    homepage = "https://wawona.io";
    license = lib.licenses.mit;
    mainProgram = "wawona-app";
    platforms = [ "aarch64-darwin" ];
  };
}
