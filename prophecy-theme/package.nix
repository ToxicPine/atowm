# The Prophecy look as a theme package. The session finds it in `share/atowm/themes`.
{ callPackage, runCommand, imagemagick }:
let
  palette = callPackage ../common/palette.nix { };
  render = callPackage ./render.nix { };
  drawings = render "atowm-prophecy-drawings" ./art;
  # The login screen has the same card.
  notice = render "atowm-notice" ./art/notice;
in runCommand "atowm-prophecy-theme" {
  nativeBuildInputs = [ imagemagick ];
  passthru = { inherit notice; };
  meta.description = "Burgundy enamel, steel and glass for the atowm desktop";
} ''
  theme="$out/share/atowm/themes/prophecy"
  mkdir -p "$theme"
  cp ${./theme.toml} "$theme/theme.toml"
  cp ${./style.css} "$theme/style.css"
  cp ${./viewer.css} "$theme/viewer.css"
  cp -r ${./icons} "$theme/icons"
  cp ${palette} "$theme/palette.json"
  cp ${./art/mesh.png} "$theme/mesh.png"
  cp ${drawings}/* "$theme"
  # The card in three pieces. A long message repeats the middle one.
  for scale in 1 2; do
    suffix=""; if [ $scale = 2 ]; then suffix=@2x; fi
    piece() {
      magick "${notice}/notice$suffix.png" -crop "x$(($2 * scale))+0+$(($3 * scale))" +repage -strip "$theme/notice-$1$suffix.png"
    }
    piece top 42 0
    piece middle 12 30
    piece bottom 44 42
  done
''
