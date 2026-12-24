{ lib, runCommandCC, makeWrapper, python314, pipewire, coreutils
, wayland, wayland-scanner, wayland-protocols }:
let
  python = python314.withPackages (p: [ p.av ]);
in runCommandCC "hyprland-rewind" {
  nativeBuildInputs = [ makeWrapper wayland-scanner ];
  buildInputs = [ python314 wayland ];
  meta = {
    description = "Rolling window recordings and desktop events for Hyprland";
    mainProgram = "hyprland-rewind";
    platforms = lib.platforms.linux;
  };
} ''
  mkdir -p "''${out:?}/lib"
  cp ${./rewind.py} "''${out}/lib/rewind.py"
  cp ${./hyprland.py} "''${out}/lib/hyprland.py"
  cp ${./matroska.py} "''${out}/lib/matroska.py"
  cp ${./window.py} "''${out}/lib/window.py"
  cp -r ${../common/src/atowm_common} "''${out}/lib/atowm_common"
  for protocol in ext-foreign-toplevel-list ext-image-capture-source ext-image-copy-capture; do
    xml="${wayland-protocols}/share/wayland-protocols/staging/''${protocol}/''${protocol}-v1.xml"
    wayland-scanner client-header "''${xml}" "''${protocol}.h"
    wayland-scanner private-code "''${xml}" "''${protocol}.c"
  done
  flags=(-O3 -fPIC -shared -Wall -Werror -I${python314}/include/python${python314.pythonVersion})
  "''${CC:?}" "''${flags[@]}" -I. ${./capture.c} ext-*.c -lwayland-client -o "''${out}/lib/capture.so"
  "''${CC}" "''${flags[@]}" ${./tiles.c} -o "''${out}/lib/tiles.so"
  makeWrapper ${python}/bin/python "''${out}/bin/hyprland-rewind" \
    --add-flags "-I ''${out}/lib/rewind.py" \
    --prefix PATH : ${lib.makeBinPath [ pipewire coreutils ]}
''
