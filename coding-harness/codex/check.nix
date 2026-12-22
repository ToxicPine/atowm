{ runCommand, client, desktop-file-utils, nodejs }:
runCommand "atowm-codex-check" {
  nativeBuildInputs = [ client client.env client.codex desktop-file-utils ];
} ''
  export HOME="''${TMPDIR}" CODEX_HOME="''${TMPDIR}/.codex"
  desktop-file-validate ${client}/share/applications/atowm-codex.desktop
  atowm-codex --version
  atowm-opencode --report </dev/null
  ${nodejs}/bin/node ${../opencode/check-legacy.mjs} ${../opencode/atowm.js}
  PYTHONPATH=${../../atowm/src} python -m unittest discover -s ${./tests} -v
  touch "''${out}"
''
