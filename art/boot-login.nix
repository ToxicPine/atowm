{ runCommand, librsvg, makeFontsConf, orbitron, dejavu_fonts }:
runCommand "atowm-meridian" {
  nativeBuildInputs = [ librsvg ];
  FONTCONFIG_FILE = makeFontsConf { fontDirectories = [ orbitron dejavu_fonts ]; };
} ''
  export XDG_CACHE_HOME="$TMPDIR/cache"
  mkdir "$out"
  cp ${./boot-login.svg} deck.svg
  cp ${../atowm/src/atowm/theme/art/meridian.png} meridian.png
  rsvg-convert deck.svg > "$out/deck.png"
''
