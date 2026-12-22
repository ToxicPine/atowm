{ lib, runCommand, makeWrapper, python3, grim, ffmpeg-headless, pipewire, coreutils }:
runCommand "sway-rewind" {
  nativeBuildInputs = [ makeWrapper ];
  meta = {
    description = "Rolling screen capture and snapshots for Sway";
    mainProgram = "sway-rewind";
    platforms = lib.platforms.linux;
  };
} ''
  makeWrapper ${python3}/bin/python "''${out}/bin/sway-rewind" \
    --add-flags "-I ${./rewind.py}" \
    --prefix PATH : ${lib.makeBinPath [ grim ffmpeg-headless pipewire coreutils ]}
''
