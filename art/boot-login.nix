{ callPackage, runCommand, librsvg, makeFontsConf, orbitron, dejavu_fonts }:
let palette = callPackage ../common/palette.nix { };
in runCommand "atowm-meridian" {
  nativeBuildInputs = [ librsvg ];
  FONTCONFIG_FILE = makeFontsConf { fontDirectories = [ orbitron dejavu_fonts ]; };
} ''
  export XDG_CACHE_HOME="$TMPDIR/cache"
  mkdir "$out"
  ${palette.render} < ${./boot-login.svg} > deck.svg
  cp ${../atowm/src/atowm/theme/art/meridian.png} meridian.png
  rsvg-convert deck.svg > "$out/deck.png"
''
