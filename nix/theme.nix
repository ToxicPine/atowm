{ lib, runCommand, python3 }:
let
  src = lib.fileset.toSource {
    root = ../python/src;
    fileset = lib.fileset.unions [
      ../python/src/atowm/__init__.py
      ../python/src/atowm/theme/__init__.py
      ../python/src/atowm/theme/accents.py
      ../python/src/atowm/theme/palette.py
    ];
  };
in runCommand "atowm-theme" { nativeBuildInputs = [ python3 ]; } ''
  cd ${src}
  python3 -B -m atowm.theme.palette ${./theme.nu} "$out"
''
