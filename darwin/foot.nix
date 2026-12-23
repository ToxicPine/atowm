# Foot's font, spacing and ANSI colors, matching the Kitty theme.
{ runCommand, python3, palette }:
runCommand "atowm-foot-config" { nativeBuildInputs = [ python3 ]; } ''
  mkdir -p "$out/foot"
  python -I - ${palette} > "$out/foot/foot.ini" <<'PY'
  import json, sys
  data = json.load(open(sys.argv[1]))
  c = {name: color.removeprefix("#") for name, color in data["terminal"].items()}
  names = ["black", "red", "green", "yellow", "blue", "magenta", "cyan", "white"]
  # Neither macOS nor many servers know foot's own name.
  print("term=xterm-256color\nfont=JetBrains Mono:size=11\npad=5x3\n[cursor]\nstyle=beam\n[colors-dark]")
  print(f"background={c['background']}\nforeground={c['white']}")
  print(f"selection-background={c['selection']}\nselection-foreground={c['bright_white']}")
  print(f"cursor={c['background']} {c['bright_cyan']}")
  for group, prefix in (("regular", ""), ("bright", "bright_")):
      for index, name in enumerate(names):
          print(f"{group}{index}={c[prefix + name]}")
  PY
''
