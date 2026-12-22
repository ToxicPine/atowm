{ lib, runCommand, makeWrapper, bash, openssh, pythonSet, codex }:
let
  env = pythonSet.mkVirtualEnv "atowm-codex-env" { atowm-codex = [ ]; };
in runCommand "atowm-codex" {
  nativeBuildInputs = [ makeWrapper ];
  passthru = { inherit env codex; };
  meta.mainProgram = "atowm-codex";
} ''
  mkdir -p "''${out}/bin"
  makeWrapper ${env}/bin/atowm-codex "''${out}/bin/atowm-codex" \
    --prefix PATH : "${lib.makeBinPath [ codex bash openssh ]}"
  mkdir -p "''${out}/share/applications"
  substitute ${./atowm-codex.desktop} "''${out}/share/applications/atowm-codex.desktop" \
    --replace-fail "Icon=chatgpt" "Icon=${./chatgpt.png}"
''
