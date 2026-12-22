{ runCommand, client, desktop-file-utils }:
runCommand "atowm-codex-check" {
  nativeBuildInputs = [ client client.env client.codex desktop-file-utils ];
} ''
  export HOME="''${TMPDIR}" CODEX_HOME="''${TMPDIR}/.codex"
  desktop-file-validate ${client}/share/applications/atowm-codex.desktop
  atowm-codex --version
  atowm-opencode --report </dev/null
  python -I -m unittest discover -s ${./tests} -v
  touch "''${out}"
''
