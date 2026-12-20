{ callPackage, lib, runCommand, selector ? ":root" }:
let
  palette = callPackage ../common/palette.nix { };
in runCommand "atowm-gtk4-theme" { } ''
  mkdir -p "$out/share/atowm"
  ${palette.render} < ${./gtk4.css} > theme.css
  substitute theme.css "$out/share/atowm/gtk4.css" \
    --replace-fail '@selector@' ${lib.escapeShellArg selector}
''
