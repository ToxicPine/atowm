{ nodejs, ... }:
{
  program = "opencode";
  launcher = "atowm-opencode";
  title = "OpenCode";
  icon = ./opencode.png;
  extras = [ "opencode" ];
  entry = ./ssh.py;
  # Prefer this launcher over the standalone 1.19 helper bundled with Codex.
  meta.priority = 4;
  install = ''
    mkdir "$plugin/tui"
    ln -s ${nodejs}/bin/node "$plugin/node"
    cp ${./proxy.mjs} "$plugin/proxy.mjs"
    cp ${./connect.sh} "$plugin/connect.sh"
    ln -s ../server.js "$plugin/tui/tui.js"
    cp ${./server.js} "$plugin/server.js"
    echo '{"plugins":["./"]}' > "$plugin/opencode.json"
  '';
}
