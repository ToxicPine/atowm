{ lib, callPackage, runCommand, makeWrapper, bash, openssh, pythonSet, codex }:
let
  env = pythonSet.mkVirtualEnv "atowm-codex-env" { atowm-codex = [ ]; };
  opencode = callPackage ../opencode/legacy.nix { inherit pythonSet; };
in runCommand "atowm-codex" {
  nativeBuildInputs = [ makeWrapper ];
  passthru = { inherit env codex opencode; };
  meta.mainProgram = "atowm-codex";
} ''
  mkdir -p "''${out}/bin"
  ln -s ${opencode}/bin/atowm-opencode "$out/bin/"
  makeWrapper ${env}/bin/atowm-codex "''${out}/bin/atowm-codex" \
    --prefix PATH : "${lib.makeBinPath [ codex bash openssh ]}"
  makeWrapper ${env}/bin/python "$out/bin/atowm-codex-action" \
    --add-flags "-I -m atowm_codex.action" \
    --prefix PATH : "${lib.makeBinPath [ codex bash openssh ]}"
  mkdir -p "''${out}/share/applications"
  substitute ${./atowm-codex.desktop} "''${out}/share/applications/atowm-codex.desktop" \
    --replace-fail "Icon=chatgpt" "Icon=${./chatgpt.png}"
''
