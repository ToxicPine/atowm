{ callPackage, runCommand, plymouth, librsvg, makeFontsConf, orbitron }:
let
  palette = callPackage ../common/palette.nix { };
  artwork = callPackage ../art/boot-login.nix { };
in runCommand "atowm-plymouth" {
  nativeBuildInputs = [ librsvg ];
  FONTCONFIG_FILE = makeFontsConf { fontDirectories = [ orbitron ]; };
} ''
  export XDG_CACHE_HOME="$TMPDIR/cache"
  dir="$out/share/plymouth/themes/atowm"
  stock=${plymouth}/share/plymouth/themes/spinner
  mkdir -p "$dir"
  # Keep the native two-step unlock dialog, keymap, messages and update modes.
  cp "$stock"/{bullet,capslock,entry,keyboard,keymap-render,lock}.png "$dir"
  cp ${artwork}/deck.png "$dir/watermark.png"
  ${palette.render} < ${./atowm.plymouth} > atowm.plymouth
  ${palette.render} < ${./pulse.svg} > pulse.svg
  ${palette.render} < ${./reveal.svg} > reveal.svg
  substitute atowm.plymouth "$dir/atowm.plymouth" --replace-fail @images@ "$dir"
  sed -n '/^\[boot-up\]/,$p' "$stock/spinner.plymouth" >> "$dir/atowm.plymouth"

  # Plymouth loops the transparent activity layer every two seconds.
  for i in {0..59}; do
    printf -v frame '%04d' "$((i + 1))"
    glow=$(awk -v n="$i" 'BEGIN { printf "%.3f", (1 - cos(n * 6.283185 / 60)) / 2 }')
    sed -e "s/@trace@/$((48 - i * 6))/g" \
        -e "s/@beam@/$((i * 13 - 135))/" -e "s/@glow@/$glow/" pulse.svg |
      rsvg-convert -o "$dir/throbber-$frame.png"
  done
  cp "$dir/throbber-0001.png" "$dir/animation-0001.png"

  # Each stop exposes one complete element, even on slow or stalled boots.
  # Leave the full skyline visible while the edge highlights finish.
  stops=(275 333 480)
  for i in {0..32}; do
    printf -v frame '%04d' "$((i + 1))"
    slide=''${stops[i]:-640}
    case "$i" in
      0) draft=visible fill=0 dash="14 7" ;;
      1) draft=visible fill=.45 dash=none ;;
      *) draft=hidden fill=0 dash=none ;;
    esac
    sed -e "s/@draft@/$draft/" -e "s/@fill@/$fill/" -e "s/@dash@/$dash/" \
        -e "s/@slide@/$slide/" -e "s/@rule@/$((8 + i * 624 / 32))/g" reveal.svg |
      rsvg-convert -o "$dir/progress-$frame.png"
  done
''
