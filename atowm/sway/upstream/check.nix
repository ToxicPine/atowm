{ runCommand, sway, python3, kitty, makeFontsConf, dejavu_fonts, mesa }:
runCommand "sway-focus-check" {
  nativeBuildInputs = [ sway python3 kitty ];
  FONTCONFIG_FILE = makeFontsConf { fontDirectories = [ dejavu_fonts ]; };
  __EGL_VENDOR_LIBRARY_FILENAMES = "${mesa}/share/glvnd/egl_vendor.d/50_mesa.json";
} ''
  export HOME=$TMPDIR
  timeout 45 python ${./check.py} -v
  touch "$out"
''
