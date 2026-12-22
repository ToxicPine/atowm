{ lib, stdenv, apple-sdk_15 }:
stdenv.mkDerivation {
  name = "atowm-mac";
  src = lib.fileset.toSource { root = ./.; fileset = lib.fileset.unions [ ./Helper.h ./main.m ./Status.m ]; };
  buildInputs = [ apple-sdk_15 ];
  buildPhase = ''
    $CC -fobjc-arc -O2 -Wall -Wextra -mmacosx-version-min=14.0 *.m \
      -framework AppKit -framework AudioToolbox -framework CoreAudio -framework CoreMediaIO \
      -framework CoreWLAN -framework IOKit -framework SystemConfiguration -o atowm-mac
  '';
  installPhase = ''install -Dm755 atowm-mac "$out/bin/atowm-mac"'';
  meta = { mainProgram = "atowm-mac"; platforms = lib.platforms.darwin; };
}
