{ lib, runCommand, ty, ruff, devEnv }:
let
  src = lib.fileset.toSource {
    root = ./.;
    fileset = lib.fileset.unions ([ ./pyproject.toml ] ++ map
      (lib.fileset.fileFilter (f: f.hasExt "py" || f.hasExt "pyi"))
      [ ./atowm ./common ./tools ./nushell-theme ]);
  };
in runCommand "atowm-types" { nativeBuildInputs = [ ty ruff ]; } ''
  cd ${src}
  ty check --python ${devEnv} --error-on-warning atowm common tools nushell-theme
  ruff check --no-cache atowm common tools nushell-theme
  touch "$out"
''
