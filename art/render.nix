{ callPackage, runCommand, librsvg }:
let palette = callPackage ../common/palette.nix { };
# Every drawing in a folder as NAME.png and NAME@2x.png, in the colours of the shared palette.
in name: drawings: runCommand name { nativeBuildInputs = [ librsvg ]; } ''
  mkdir "$out"
  for drawing in ${drawings}/*.svg; do
    name=$(basename "$drawing" .svg)
    ${palette.render} < "$drawing" > face.svg
    rsvg-convert face.svg > "$out/$name.png"
    rsvg-convert --zoom 2 face.svg > "$out/$name@2x.png"
  done
''
