{ lib, stdenv, writeTextFile, runtimeShell, shellcheck-minimal, kitty, foot, viewer }:
let
  # Keep this in step with CLOSING_TERMINAL in atowm_common.
  terminal = if stdenv.isDarwin then lib.getExe foot
    else "${kitty}/bin/kitty -o close_on_child_death=yes";
in writeTextFile {
  name = "on-remote";
  destination = "/bin/on-remote";
  executable = true;
  text = ''
    #!${runtimeShell}
    set -eu
    : "''${ATOWM_SSH_DESTINATION:?Expected an SSH workspace}"
    if [[ ''${1-} == --cwd ]]; then
      export ATOWM_REMOTE_PATH="''${2:?Expected an absolute remote directory}"
      shift 2
    fi
    if [[ ''${1-} == -- ]]; then shift; fi
    exec ${terminal} ${viewer}/bin/atowm-ssh @workspace -- "$@"
  '';
  checkPhase = ''
    ${shellcheck-minimal}/bin/shellcheck --norc -x --enable=all --severity=style "''${target}"
  '';
}
