{ lib, runCommand, ty, ruff, devEnv, codex-requests }:
let
  src = lib.fileset.toSource {
    root = ./.;
    fileset = lib.fileset.unions ([ ./pyproject.toml ] ++ map
      (lib.fileset.fileFilter (f: f.hasExt "py" || f.hasExt "pyi"))
      [ ./atowm ./coding-harness ./common ./remote ./viewer ./tools ./kitty-theme ./nushell-theme ]);
  };
in runCommand "atowm-types" { nativeBuildInputs = [ ty ruff ]; } ''
  cd ${src}
  diff -u atowm/src/atowm/codex/requests.py ${codex-requests}
  ty check --python ${devEnv} --error-on-warning .
  ruff check --no-cache .
  ruff format --check --no-cache atowm/src common/src tools/src
  touch "$out"
''
