{ runCommand, librsvg, makeFontsConf, orbitron, dejavu_fonts }:
runCommand "atowm-meridian" {
  nativeBuildInputs = [ librsvg ];
  FONTCONFIG_FILE = makeFontsConf { fontDirectories = [ orbitron dejavu_fonts ]; };
} ''
  mkdir "$out"
  cp ${./deck.svg} deck.svg
  cp ${../../python/src/atowm/theme/art/meridian.png} meridian.png
  rsvg-convert deck.svg > "$out/deck.png"
''
