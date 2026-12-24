# The files that this theme shares with the Sway desktop, or draws in its colours.
{ callPackage, runCommand, imagemagick }:
let
  palette = callPackage ../../../../common/palette.nix { };
  drawings = callPackage ../../../../art/render.nix { } "atowm-prophecy-drawings" ./.;
  notice = callPackage ../../../../art/notice.nix { };
in runCommand "atowm-prophecy-art" { nativeBuildInputs = [ imagemagick ]; } ''
  mkdir "$out"
  cp ${palette} "$out/palette.json"
  cp ${../../../../atowm/src/atowm/theme/art/mesh.png} "$out/mesh.png"
  cp ${drawings}/* "$out"
  # The card in three pieces. A long message repeats the middle one.
  for scale in 1 2; do
    suffix=""; if [ $scale = 2 ]; then suffix=@2x; fi
    piece() {
      magick "${notice}/notice$suffix.png" -crop "x$(($2 * scale))+0+$(($3 * scale))" +repage -strip "$out/notice-$1$suffix.png"
    }
    piece top 42 0
    piece middle 12 30
    piece bottom 44 42
  done
''
