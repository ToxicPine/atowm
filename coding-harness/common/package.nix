{ lib, runCommand, makeWrapper, nodejs, openssh, pythonSet, writeText, plugin, cli }:
let
  env = pythonSet.mkVirtualEnv "atowm-harness-env" { atowm-harness = spec.extras or [ ]; };
  hook = script: { type = "command"; command = "${env}/bin/python -I ${script}"; timeout = 2; };
  manifest = writeText "plugin.json" (builtins.toJSON {
    name = "atowm";
    version = "0.1.0";
    author.name = "ToxicPine";
    license = "MIT";
    description = "Report turn activity to the ATOWM workspace.";
  });
  spec = lib.callPackageWith { inherit lib hook manifest writeText nodejs; } plugin { };
  inherit (spec) program title launcher install;
in runCommand launcher {
  nativeBuildInputs = [ makeWrapper ];
  passthru = { inherit cli env; };
  meta = { mainProgram = launcher; } // (spec.meta or { });
} ''
  plugin="$out/share/${launcher}"
  mkdir -p "$plugin" "$out/share/applications"
  ${install}
  makeWrapper ${env}/bin/python "$out/bin/${launcher}" \
    --add-flags "-I ${spec.entry or "-m atowm_harness.plugins"} ${program} $plugin" \
    --prefix PATH : "$out/bin:${lib.makeBinPath [ cli openssh ]}"
  cat > "$out/share/applications/${launcher}.desktop" <<EOF
  [Desktop Entry]
  Type=Application
  Name=${title}
  Exec=${launcher}
  Terminal=true
  Icon=${spec.icon or "utilities-terminal"}
  Categories=Development;ConsoleOnly;
  X-Atowm-RemoteBackend=true
  EOF
''
