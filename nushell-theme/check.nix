{ pkgs, theme }:
pkgs.runCommand "atowm-nushell-test" {
  nativeBuildInputs = [ theme.env pkgs.nushell ];
} ''
  cd ${./.}
  python -B -m unittest discover -s tests -v
  test ! -e ${theme}/share/atowm/kitty.conf
  export HOME="$TMPDIR/home" TERM=xterm-256color XDG_DATA_DIRS=${theme}/share LANG=C.UTF-8
  mkdir -p "$HOME/.config/nushell"
  touch "$HOME/.config/nushell/"{env,config}.nu
  unset NO_COLOR LS_COLORS
  nu --no-history --login -e 'source ${./tests/theme.nu}; exit' </dev/null
  test -e "$HOME/theme-ok"
  LS_COLORS=custom nu --no-history -e 'use std/assert; assert equal $env.LS_COLORS custom; exit' </dev/null
  NO_COLOR=1 nu --no-history -e 'use std/assert; assert ($env.LS_COLORS? == null); exit' </dev/null
  touch "$out"
''
