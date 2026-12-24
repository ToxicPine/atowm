{ lib, runCommand, makeWrapper, gitMinimal, openssh, pythonSet, codex }:
let
  env = pythonSet.mkVirtualEnv "atowm-action-env" { atowm-action = [ ]; };
  path = lib.makeBinPath [ gitMinimal openssh ];
in runCommand "atowm-action" {
  nativeBuildInputs = [ makeWrapper gitMinimal ];
  passthru = { inherit env codex; };
  meta = {
    description = "Take Action’s chat terminal and SSH helper";
    mainProgram = "atowm-action-host";
  };
} ''
  ${env}/bin/python -I -m unittest discover -s ${./tests} -v
  # History needs a stable command across upgrades. Leave the user’s codex on PATH alone.
  makeWrapper ${lib.getExe codex} "$out/bin/atowm-action-codex"
  for command in take-action=terminal action-host=host; do
    makeWrapper ${env}/bin/python "$out/bin/atowm-''${command%=*}" \
      --prefix PATH : "$out/bin:${path}" --add-flags "-I -m atowm_action.''${command#*=}"
  done
''
