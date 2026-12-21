{ callPackage, runCommand, librsvg }:
let palette = callPackage ../common/palette.nix { };
in runCommand "atowm-notice" { nativeBuildInputs = [ librsvg ]; } ''
  mkdir "$out"
  render() {
    ${palette.render} < "$1" > face.svg
    rsvg-convert face.svg > "$out/$2.png"
    rsvg-convert --zoom 2 face.svg > "$out/$2@2x.png"
  }
  render ${./notice.svg} notice
  render ${./notice-leader.svg} notice-leader
''
