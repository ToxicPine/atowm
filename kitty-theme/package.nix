{ runCommand, pythonSet }:
let
  env = pythonSet.mkVirtualEnv "atowm-kitty-theme-env" { atowm-kitty-theme = [ ]; };
in runCommand "atowm-kitty-theme" {
  nativeBuildInputs = [ env ];
  passthru = { inherit env; };
} ''
  python -B ${./kitty_theme.py} "$out"
''
