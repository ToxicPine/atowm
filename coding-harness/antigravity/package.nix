{ writeText, manifest, hook, ... }:
let
  command = hook ./hooks.py;
  hooks = writeText "hooks.json" (builtins.toJSON {
    atowm = { PreInvocation = [ command ]; Stop = [ command ]; };
  });
in {
  program = "agy";
  launcher = "atowm-antigravity";
  title = "Antigravity";
  install = ''
    dir="$plugin/.agents/plugins/atowm"
    mkdir -p "$dir"
    cp ${manifest} "$dir/plugin.json"
    cp ${hooks} "$dir/hooks.json"
  '';
}
