{ ... }:
{
  program = "opencode";
  launcher = "atowm-opencode";
  title = "OpenCode";
  icon = ./opencode.png;
  extras = [ "opencode" ];
  # Prefer this launcher over the standalone 1.19 helper bundled with Codex.
  meta.priority = 4;
  install = ''
    cp ${./server.js} "$plugin/server.js"
    echo '{"plugins":["./"]}' > "$plugin/opencode.json"
  '';
}
