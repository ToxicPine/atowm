{ runCommand, python3 }:
let
  # A single build input for the Python wheel and native theme templates.
  palette = runCommand "atowm-palette.json" {
    passthru.render = "${python3.interpreter} -I ${./render.py} ${palette}";
  } ''
    ${python3.interpreter} -I ${./src/atowm_common/colors.py} > "$out"
  '';
in palette
