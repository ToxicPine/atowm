{ runCommand, pythonSet }:
let
  env = pythonSet.mkVirtualEnv "atowm-nushell-theme-env" { atowm-nushell-theme = [ ]; };
in runCommand "atowm-nushell-theme" {
  nativeBuildInputs = [ env ];
  passthru = { inherit env; };
} ''
  cp ${./theme.nu.in} theme.nu.in
  cp ${./nushell_theme.py} nushell_theme.py
  python -B nushell_theme.py "$out"
''
