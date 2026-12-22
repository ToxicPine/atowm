{ lib, runCommand, makeWrapper, openssh, pythonSet }:
let
  env = pythonSet.mkVirtualEnv "atowm-harness-env" { atowm-harness = [ ]; };
in runCommand "atowm-opencode" { nativeBuildInputs = [ makeWrapper ]; } ''
  makeWrapper ${env}/bin/python "$out/bin/atowm-opencode" \
    --add-flags "-I ${./legacy.py}" --prefix PATH : "${lib.makeBinPath [ openssh ]}"
''
