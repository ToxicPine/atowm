{ runCommand, pythonSet }:
let
  env = pythonSet.mkVirtualEnv "atowm-tools-env" { atowm-tools = [ ]; };
in runCommand "atowm-tools" {
  meta.mainProgram = "atowmctl";
  passthru = { inherit env; };
} ''
  mkdir -p "$out/bin"
  ln -s ${env}/bin/atowmctl "$out/bin/atowmctl"
''
