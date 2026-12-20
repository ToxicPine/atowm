"""Generate one dark palette for Nushell and Kitty at Nix build time."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from atowm_common.colors import HUES, palette


def kitty_config(colors: dict[str, str]) -> str:
    lines = [
        "font_family JetBrains Mono",
        "font_size 11",
        "window_padding_width 7.5 9",
        f"background {colors['background']}",
        f"foreground {colors['white']}",
        f"selection_background {colors['selection']}",
        f"selection_foreground {colors['bright_white']}",
        f"cursor {colors['bright_cyan']}",
        f"cursor_text_color {colors['background']}",
    ]
    ansi = ("black", *HUES, "white")
    for offset, prefix in ((0, ""), (8, "bright_")):
        for index, name in enumerate(ansi, offset):
            lines.append(f"color{index} {colors[prefix + name]}")
    return "\n".join(lines) + "\n"


def generate(output: Path) -> None:
    template = Path(__file__).with_name("theme.nu.in")
    colors = palette()
    script = output / "share/nushell/vendor/autoload/50-atowm.nu"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(template.read_text().replace("@palette@", json.dumps(colors, indent=4)))
    (output / "share/atowm").mkdir(exist_ok=True)
    (output / "share/atowm/kitty.conf").write_text(kitty_config(colors))


if __name__ == "__main__":
    generate(Path(sys.argv[1]))
