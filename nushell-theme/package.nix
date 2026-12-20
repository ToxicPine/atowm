{ runCommand, pythonSet }:
let
  env = pythonSet.mkVirtualEnv "atowm-theme-env" { atowm-nushell-theme = [ ]; };
in runCommand "atowm-theme" {
  nativeBuildInputs = [ env ];
  passthru = { inherit env; };
} ''
  cp ${./generate.py} generate.py
  cp ${./theme.nu.in} theme.nu.in
  python -B generate.py "$out"
''
