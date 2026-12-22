{ runCommand, client, desktop-file-utils }:
runCommand "atowm-codex-check" {
  nativeBuildInputs = [ client client.env client.codex desktop-file-utils ];
} ''
  export HOME="''${TMPDIR}/home" CODEX_HOME="''${TMPDIR}/home/.codex"
  mkdir -p "''${CODEX_HOME}"
  desktop-file-validate ${client}/share/applications/atowm-codex.desktop
  export TMPDIR="''${HOME}/tmp"
  mkdir "''${TMPDIR}"
  atowm-codex --version
  python -I -m unittest discover -s ${./tests} -v
  touch "''${out}"
''
