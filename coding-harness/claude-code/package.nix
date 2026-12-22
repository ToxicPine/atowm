{ lib, writeText, manifest, hook }:
let
  hooks = writeText "hooks.json" (builtins.toJSON {
    hooks = lib.genAttrs [
      "UserPromptSubmit" "PermissionRequest" "PostToolBatch" "Stop" "StopFailure" "Interrupt"
    ] (_: [ { hooks = [ (hook ./hooks.py) ]; } ]);
  });
in {
  program = "claude";
  launcher = "atowm-claude";
  title = "Claude Code";
  icon = ./claude.png;
  install = ''
    mkdir -p "$plugin/.claude-plugin" "$plugin/hooks"
    cp ${manifest} "$plugin/.claude-plugin/plugin.json"
    cp ${hooks} "$plugin/hooks/hooks.json"
  '';
}
