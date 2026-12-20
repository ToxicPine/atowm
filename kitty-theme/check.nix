{ pkgs, theme }:
let
  linux = pkgs.stdenv.isLinux;
in pkgs.runCommand "atowm-kitty-test" {
  nativeBuildInputs = [ theme.env ] ++ pkgs.lib.optional linux pkgs.kitty;
} ''
  cd ${./.}
  python -B -m unittest discover -s tests -v
  test -f ${theme}/share/atowm/kitty.conf
  test ! -e ${theme}/share/nushell
  ${pkgs.lib.optionalString linux ''
    export HOME="$TMPDIR/home"
    mkdir -p "$HOME"
    kitty +runpy '
from kitty.config import load_config
errors = []
options = load_config("${theme}/share/atowm/kitty.conf", accumulate_bad_lines=errors)
assert not errors, errors
assert options.font_size == 11
padding = options.window_padding_width
assert padding.top == padding.bottom == options.font_size / 4
assert padding.left == padding.right == options.font_size / 2
assert options.placement_strategy == "top-left"
assert options.background != options.foreground
'
  ''}
  touch "$out"
''
