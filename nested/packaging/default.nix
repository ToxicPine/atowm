{ runCommand, palette, librsvg, desktop-file-utils }:
runCommand "atowm-nested-desktop" {
  nativeBuildInputs = [ desktop-file-utils librsvg ];
} ''
  desktop="$out/share/applications/atowm-nested.desktop"
  install -Dm644 ${./atowm-nested.desktop} "$desktop"
  desktop-file-validate "$desktop"

  icons="$out/share/icons/hicolor"
  svg="$icons/scalable/apps/atowm-nested.svg"
  mkdir -p "$(dirname "$svg")"
  ${palette.render} < ${./atowm-nested.svg} > "$svg"
  install -Dm644 ${./atowm-nested-symbolic.svg} "$icons/symbolic/apps/atowm-nested-symbolic.svg"
  for size in 16 22 24 32 48 64 96 128 256 512; do
    dir="$icons/''${size}x$size/apps"
    mkdir -p "$dir"
    rsvg-convert -w "$size" -h "$size" "$svg" > "$dir/atowm-nested.png"
  done
''
